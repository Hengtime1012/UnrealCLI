"""Vector search over the tool catalog: an optional second way to match text.

BM25 finds a tool when the request and the tool share words. An embedding model places both
in one space by meaning, so "make it see-through" can land near a tool about opacity. This
module stores one embedding per tool in a sqlite-vec index and lets a request be matched

* by vectors alone (``ucli vectors search --mode vector``), or
* by a blend of BM25 and vectors (``--mode hybrid``), which can also replace the text score
  inside the full router (``ucli route --vectors``), so the vocabulary, the knowledge graph
  and the task kits work on top of it unchanged.

It is off unless asked for. The core stays standard library only: ``sqlite-vec``,
``onnxruntime``, ``tokenizers`` and ``numpy`` come with the ``vectors`` extra and are
imported by the function that needs them. The prompt hook, the gateway and the editor
plugin do not use it.

The index is a SQLite file of its own next to the graph (``graph.vectors.db``). Embeddings
are derived from the engine's tool text, so it is as private as the graph: never commit it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import urllib.request
from array import array
from typing import Any, Iterator, Protocol, Sequence

from .decision import Decision
from .graph.build import replace_file
from .graph.store import Graph, Node, readonly_uri
from .lexicon import Lexicon
from .paths import cache_dir
from .router import RankedTool, Router, RouterConfig
from .text import split_identifier, strip_negated
from .tokens import TokenCounter

FORMAT_VERSION = 1
INSTALL_HINT = "pip install 'unrealcli[vectors] @ git+https://github.com/Hengtime1012/UnrealCLI'"

MODE_VECTOR, MODE_HYBRID = "vector", "hybrid"
MODES = (MODE_VECTOR, MODE_HYBRID)
# How many nearest tools a request is compared with: as many as BM25 hands the router.
POOL = 200
# Equal say for words and meaning. On the dev split, with the names-only catalog, every
# weight from 0.4 to 0.6 scored within a request or two of the others, so the middle is kept.
VECTOR_WEIGHT = 0.5

MODEL_NAME = "all-MiniLM-L6-v2"
MODEL_ENV = "UCLI_VECTOR_MODEL"
MODEL_FILES = ("model.onnx", "tokenizer.json")
# The ONNX export of sentence-transformers/all-MiniLM-L6-v2 (Apache 2.0) that Chroma
# publishes as the default embedding model of its database.
MODEL_URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
MODEL_SHA256 = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
MODEL_MAX_TOKENS = 256  # what the model was made for; a longer description is cut
BATCH = 64

# Words in a toolset's name that say it is a toolset, not what it is about.
_NAME_NOISE = frozenset({"toolset", "toolsets", "tools", "tool", "editor", "subsystem", "library"})


class VectorsUnavailable(RuntimeError):
    """The ``vectors`` extra, the model or a usable index is missing; the message says which."""


# -- embedding -----------------------------------------------------------------------------


class Embedder(Protocol):
    """Turns text into vectors. A hosted embedding service fits behind the same two calls.

    ``name`` is recorded with the index, and an index made by one model is never searched
    with another. Requests and documents have a method each because some models embed the
    two differently; a model that does not can use one for both.
    """

    name: str
    dimensions: int

    def embed_documents(self, texts: Sequence[str]) -> list[Sequence[float]]: ...

    def embed_query(self, text: str) -> Sequence[float]: ...


class MiniLMEmbedder:
    """all-MiniLM-L6-v2 on the CPU through ONNX Runtime: no key, no network after the download."""

    name = MODEL_NAME
    dimensions = 384

    def __init__(self, folder: str | None = None) -> None:
        folder = folder or model_dir()
        missing = [name for name in MODEL_FILES if not os.path.isfile(os.path.join(folder, name))]
        if missing:
            raise VectorsUnavailable(f"the embedding model is not at {folder} ({', '.join(missing)} missing). Get it with: ucli vectors build")
        try:
            import numpy
            import onnxruntime
            from tokenizers import Padding, Tokenizer, Truncation
        except ImportError as error:
            raise VectorsUnavailable(f"vector search needs the vectors extra ({error}). Install it with: {INSTALL_HINT}") from error
        self._numpy = numpy
        tokenizer = Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))
        tokenizer.truncation = Truncation(max_length=MODEL_MAX_TOKENS)
        tokenizer.padding = Padding()
        self._tokenizer = tokenizer.compile()
        self._session = onnxruntime.InferenceSession(os.path.join(folder, "model.onnx"), providers=["CPUExecutionProvider"])

    def embed_documents(self, texts: Sequence[str]) -> list[Sequence[float]]:
        np = self._numpy
        out: list[Sequence[float]] = []
        for start in range(0, len(texts), BATCH):
            encoded = self._tokenizer.encode_batch(list(texts[start:start + BATCH]))
            ids = np.array([item.ids for item in encoded], dtype=np.int64)
            mask = np.array([item.attention_mask for item in encoded], dtype=np.int64)
            hidden = self._session.run(None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
            # The model's own recipe: the mean of the token vectors, padding left out, at length 1.
            pooled = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
            pooled = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
            out.extend(row.tolist() for row in pooled)
        return out

    def embed_query(self, text: str) -> Sequence[float]:
        return self.embed_documents([text])[0]


def model_dir() -> str:
    """Where the model's files are: ``UCLI_VECTOR_MODEL``, else the per-user cache folder."""
    explicit = os.environ.get(MODEL_ENV)
    return os.path.abspath(explicit) if explicit else os.path.join(cache_dir(), "models", MODEL_NAME)


def model_present(folder: str | None = None) -> bool:
    folder = folder or model_dir()
    return all(os.path.isfile(os.path.join(folder, name)) for name in MODEL_FILES)


def download_model(folder: str | None = None, url: str = MODEL_URL, sha256: str = MODEL_SHA256) -> str:
    """Fetch the model once, check it against the pinned hash, and put its two files in place.

    Nothing is unpacked before the hash matches, and only the two files the embedder reads
    are taken out of the archive, by name.
    """
    folder = folder or model_dir()
    parent = os.path.dirname(folder)
    os.makedirs(parent, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ucli-model-", dir=parent) as scratch:
        archive = os.path.join(scratch, "model.tar.gz")
        digest = hashlib.sha256()
        try:
            with urllib.request.urlopen(url, timeout=60) as reply, open(archive, "wb") as handle:
                while chunk := reply.read(1 << 20):
                    digest.update(chunk)
                    handle.write(chunk)
        except OSError as error:
            raise VectorsUnavailable(f"could not download the embedding model from {url}: {error}. Put {' and '.join(MODEL_FILES)} in a folder and name it with {MODEL_ENV}.") from error
        if digest.hexdigest() != sha256:
            raise VectorsUnavailable(f"the file at {url} is not the expected model (SHA-256 {digest.hexdigest()}, expected {sha256}); nothing was installed")
        os.makedirs(folder, exist_ok=True)
        with tarfile.open(archive) as tar:
            for member in tar:
                name = member.name.rsplit("/", 1)[-1]
                source = tar.extractfile(member) if member.isfile() and name in MODEL_FILES else None
                if source is None:
                    continue
                unpacked = os.path.join(scratch, name)
                with source, open(unpacked, "wb") as target:
                    shutil.copyfileobj(source, target)
                os.replace(unpacked, os.path.join(folder, name))
    return folder


# -- the index -----------------------------------------------------------------------------


def tool_document(node: Node) -> str:
    """What is embedded for a tool: its name in words, its toolset's topic, its description."""
    name = " ".join(split_identifier(str(node.data.get("short") or node.name)))
    toolset = str(node.data.get("toolset") or "").rsplit(".", 1)[-1]
    topic = " ".join(word for word in split_identifier(toolset) if word not in _NAME_NOISE)
    text = f"{name} ({topic})" if topic else name
    description = " ".join(str(node.data.get("description") or "").split())
    return f"{text}: {description}" if description else text


def _digest(documents: Sequence[tuple[str, str]]) -> str:
    """Identifies the tools an index was built from, so a stale one is noticed."""
    return hashlib.sha256(json.dumps(sorted(documents), ensure_ascii=False).encode("utf-8")).hexdigest()


def default_index_path(db_path: str) -> str:
    """``graph.db`` -> ``graph.vectors.db``, in the same (never committed) folder."""
    return os.path.splitext(db_path)[0] + ".vectors.db"


def _load_extension(db: sqlite3.Connection) -> None:
    try:
        import sqlite_vec
    except ImportError as error:
        raise VectorsUnavailable(f"vector search needs the vectors extra ({error}). Install it with: {INSTALL_HINT}") from error
    if not hasattr(db, "enable_load_extension"):
        raise VectorsUnavailable("this Python's sqlite3 was built without extension loading, which sqlite-vec needs; use a Python from python.org or uv")
    db.enable_load_extension(True)
    try:
        sqlite_vec.load(db)
    finally:
        db.enable_load_extension(False)


def _blob(vector: Sequence[float]) -> bytes:
    return array("f", vector).tobytes()


class VectorIndex:
    """One embedding per tool in a sqlite-vec table, searched by cosine distance.

    The search is exact: sqlite-vec compares the request with every vector. For a catalog of
    a few thousand tools that takes about a millisecond, and an approximate index would only
    add a way to be wrong.
    """

    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.meta: dict[str, Any] = {key: json.loads(value) for key, value in db.execute("SELECT key, value FROM meta")}

    @classmethod
    def build(cls, graph: Graph, embedder: Embedder, path: str = ":memory:") -> "VectorIndex":
        """Embed every tool of a graph. A file is replaced only once the new one is complete."""
        nodes = list(graph.nodes("tool"))
        if not nodes:
            raise VectorsUnavailable("the graph holds no tools to embed")
        documents = [(node.key, tool_document(node)) for node in nodes]
        vectors = embedder.embed_documents([text for _name, text in documents])
        target = path if path == ":memory:" else path + ".tmp"
        if target != ":memory:":
            with contextlib.suppress(FileNotFoundError):
                os.remove(target)
        db = sqlite3.connect(target)
        try:
            _load_extension(db)
            db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE tools(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)")
            db.execute(f"CREATE VIRTUAL TABLE embeddings USING vec0(embedding float[{int(embedder.dimensions)}] distance_metric=cosine)")
            meta = {"format": FORMAT_VERSION, "model": embedder.name, "dimensions": embedder.dimensions, "tools": len(nodes), "documents_sha256": _digest(documents)}
            db.executemany("INSERT INTO meta VALUES(?, ?)", [(key, json.dumps(value)) for key, value in meta.items()])
            db.executemany("INSERT INTO tools VALUES(?, ?)", [(number, name) for number, (name, _text) in enumerate(documents, start=1)])
            db.executemany("INSERT INTO embeddings(rowid, embedding) VALUES(?, ?)", [(number, _blob(vector)) for number, vector in enumerate(vectors, start=1)])
            db.commit()
        except BaseException:
            db.close()
            if target != ":memory:":
                with contextlib.suppress(OSError):
                    os.remove(target)
            raise
        if target == ":memory:":
            return cls(db)
        db.close()
        try:
            replace_file(target, path)
        except PermissionError as error:  # Windows, while another process has the index open
            with contextlib.suppress(OSError):
                os.remove(target)
            raise VectorsUnavailable(f"could not replace {path}: another program has it open. Close it and run the build again; the old index is unchanged") from error
        return cls.open(path)

    @classmethod
    def open(cls, path: str) -> "VectorIndex":
        if not os.path.isfile(path):
            raise VectorsUnavailable(f"no vector index at {path}. Build one with: ucli vectors build")
        db = sqlite3.connect(readonly_uri(path), uri=True)
        try:
            _load_extension(db)
            index = cls(db)
        except sqlite3.DatabaseError as error:
            db.close()
            raise VectorsUnavailable(f"{path} is not a vector index ({error}). Build it again with: ucli vectors build") from error
        except BaseException:
            db.close()
            raise
        if index.meta.get("format") != FORMAT_VERSION:
            db.close()
            raise VectorsUnavailable(f"{path} was written by another version of ucli. Build it again with: ucli vectors build")
        return index

    def check(self, graph: Graph, embedder: Embedder) -> None:
        """Refuse an index made by another model, or from a catalog that has changed since."""
        if (self.meta.get("model"), self.meta.get("dimensions")) != (embedder.name, embedder.dimensions):
            raise VectorsUnavailable(f"the vector index was made with {self.meta.get('model')}, not {embedder.name}. Build it again with: ucli vectors build")
        if self.meta.get("documents_sha256") != _digest([(node.key, tool_document(node)) for node in graph.nodes("tool")]):
            raise VectorsUnavailable("the tool catalog changed since the vector index was built. Build it again with: ucli vectors build")

    def search(self, vector: Sequence[float], limit: int = 10) -> list[tuple[str, float]]:
        """``[(tool name, cosine similarity)]``, nearest first."""
        rows = self.db.execute(
            "SELECT tools.name, near.distance FROM (SELECT rowid, distance FROM embeddings WHERE embedding MATCH ? AND k = ?) AS near "
            "JOIN tools ON tools.id = near.rowid ORDER BY near.distance, tools.name",
            (_blob(vector), int(limit)),
        )
        return [(str(name), 1.0 - float(distance)) for name, distance in rows]

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "VectorIndex":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


# -- ranking -------------------------------------------------------------------------------


def scale(similar: Sequence[tuple[int, float]]) -> dict[int, float]:
    """Similarities stretched so the nearest tool scores 1 and the farthest of the pool 0.

    Cosine similarities of short texts sit close together; without this the blend would be
    decided by BM25, whose scores spread over the whole range.
    """
    if not similar:
        return {}
    values = [value for _key, value in similar]
    top, bottom = max(values), min(values)
    if top <= bottom:
        return {key: 1.0 for key, _value in similar}
    return {key: (value - bottom) / (top - bottom) for key, value in similar if value > bottom}


def blend(lexical: dict[int, float], semantic: dict[int, float], weight: float = VECTOR_WEIGHT) -> dict[int, float]:
    """A weighted sum of the two scores, normalized to the best tool as BM25's own score is.

    A tool only one side found keeps that side's share. When a side found nothing at all,
    the other decides alone.
    """
    if not lexical or not semantic:
        return dict(lexical or semantic)
    mixed = {key: (1.0 - weight) * lexical.get(key, 0.0) + weight * semantic.get(key, 0.0) for key in {*lexical, *semantic}}
    top = max(mixed.values())
    return {key: value / top for key, value in mixed.items() if value > 0} if top > 0 else {}


class VectorRouter(Router):
    """The router with its text score taken from vectors, or from BM25 and vectors blended.

    Everything after the text score is the parent's: the toolset prior, the vocabulary, the
    graph grounding, the task kits and the pack. With ``RouterConfig.lexical_only()`` those
    are off and the ranking is the text score alone, which is what the search command and
    the benchmark's text-only rows use.
    """

    def __init__(
        self,
        graph: Graph,
        index: VectorIndex,
        embedder: Embedder,
        lexicon: Lexicon | None = None,
        config: RouterConfig | None = None,
        counter: TokenCounter | None = None,
        *,
        mode: str = MODE_HYBRID,
    ) -> None:
        super().__init__(graph, lexicon, config, counter)
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r}; use {' or '.join(MODES)}")
        index.check(graph, embedder)
        self.index = index
        self.embedder = embedder
        self.mode = mode
        self._ids = {node.key: node.id for node in graph.nodes("tool")}
        self._asked = ""
        self._last: tuple[str, dict[int, float]] = ("", {})

    def semantic_scores(self, request: str) -> dict[int, float]:
        """How near each tool is to the request in meaning, from 0 to 1."""
        text = strip_negated(request).strip()  # as for BM25: what not to do must not be found
        if not text:
            return {}
        if self._last[0] != text:
            near = self.index.search(self.embedder.embed_query(text), POOL)
            self._last = (text, scale([(self._ids[name], value) for name, value in near]))
        return dict(self._last[1])

    def _meaning(self, decision: Decision) -> str:
        """The request as it is embedded. With graph grounding on, an asset's own name gives
        way to its class ("make PT_Red shinier" -> "make paint shinier"), for the reason BM25's
        query leaves it out: the name says little about which tool to use."""
        text = decision.request
        if self.config.use_entities:
            for entity in sorted(decision.entities, key=lambda item: -len(item.text)):
                if entity.exact and entity.text:
                    text = text.replace(entity.text, " ".join(split_identifier(entity.class_hint or "")))
        return text

    def rank(self, decision: Decision, limit: int = 50) -> list[RankedTool]:
        self._asked = self._meaning(decision)
        return super().rank(decision, limit)

    def _text_scores(self, weights: dict[str, float]) -> dict[int, float]:
        semantic = self.semantic_scores(self._asked)
        return semantic if self.mode == MODE_VECTOR else blend(super()._text_scores(weights), semantic)


@contextlib.contextmanager
def open_router(graph: Graph, counter: TokenCounter | None = None, *, index_path: str | None = None, text_only: bool = False, mode: str = MODE_HYBRID) -> Iterator[VectorRouter]:
    """A router on the index next to ``graph``, with the local model."""
    with VectorIndex.open(index_path or default_index_path(graph.path)) as index:
        config = RouterConfig.lexical_only() if text_only else None
        yield VectorRouter(graph, index, MiniLMEmbedder(), config=config, counter=counter, mode=mode)
