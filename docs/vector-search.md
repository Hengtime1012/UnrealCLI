# Vector search

BM25 finds a tool when the request and the tool share words. Vector search compares what they
mean: a small embedding model turns each tool and each request into a vector, and the tools
whose vectors point the same way as the request's come first. UnrealCLI can use it alone, blended
with BM25, or inside the full router. It is an optional extra and off unless asked for: the prompt
hook, the gateway and the editor plugin do not use it, and the core still needs nothing but
Python.

**What the measurements say, in short.** On tool names alone, vectors by themselves did not beat
BM25. Blended with it, they put the right tool first more often on the test requests, alone and
inside the router, but did not reliably get it into the first ten more often. The fresh set is
smaller: there the right tool came first more often too, but every interval includes zero. On
dev, which the router's rules were tuned on, the blend did not help the router. What it does with
the engine's own tool descriptions, and for an agent, has not been measured yet.

## Use it

```
pip install 'unrealcli[vectors] @ git+https://github.com/Hengtime1012/UnrealCLI'
ucli vectors build                                        # embeds the tools of the project's graph
ucli vectors search "make the mesh see-through"           # BM25 and vectors, blended
ucli vectors search --mode vector "make the mesh see-through"
ucli vectors search --mode bm25 "make the mesh see-through"
ucli route --vectors "make SM_Door see-through"           # the blend inside the full router
```

The first `build` downloads the model (83 MB, checked against a hash in the code) to the
per-user cache folder. After that nothing leaves the machine. To install it by hand, put
`model.onnx` and `tokenizer.json` in a folder and name it with `UCLI_VECTOR_MODEL`. Run `build`
again after `ucli index`: an index made from another catalog, or with another model, is refused.

## How it works

The code is one file, [`vectors.py`](../plugin/UnrealCLI/Content/Python/ucli/vectors.py).

1. **Embed.** Each tool becomes a short text: its name in words, its toolset's topic and its
   description. `all-MiniLM-L6-v2` turns that into 384 numbers, on the CPU through ONNX Runtime.
   It reads up to 256 word pieces; a longer description is cut.
2. **Store.** The vectors go into a [sqlite-vec](https://github.com/asg017/sqlite-vec) table in a
   file of its own, `graph.vectors.db`, next to the graph. The graph is a SQLite file already, so
   this adds no server and no second kind of storage. The search is exact, by cosine distance: it
   compares the request with every tool. At this size that is quick, and an approximate index
   would only add a way to miss.
3. **Blend.** Cosine similarities sit in a narrow band, so those of the nearest 200 tools are
   stretched to run from 0 to 1, as BM25's scores already do. The blend is the mean of the two. A
   tool that only one side found keeps that side's half.
4. **Route.** `VectorRouter` replaces the router's text score with the blend and changes nothing
   else: the vocabulary, the knowledge graph, the task kits and the pack work on top of it. An
   asset named in the request is embedded as its class, since its name says little about which
   tool to use. The rule that treats a match sharing no word with the request as a guess is kept,
   so there the router still adds its fallback tools, and stays silent if nobody asked it.

**Another model.** `Embedder` is two methods, one for tools and one for a request, plus a name and
a size. A hosted embedding service or a larger local model fits behind it; the index records
which model made it.

**The index is private.** It is derived from the engine's tool text, so treat it like the graph:
do not commit or share it. `.gitignore` covers it.

## What was measured

`ucli bench vectors` ranks the labeled requests of [the routing eval set](../evals/README.md) with
the text match swapped and everything else the same.

The tables below use a **names-only catalog**: the real names of the engine's tools and no other
text, because descriptions are Epic's and cannot be published. That makes the run repeatable by
anyone, without an engine, but it is a poorer catalog than the one the router reads. **Compare
these numbers with each other, not with those in [benchmarks.md](benchmarks.md).** The full router
is ranked as well, with its vocabulary, but its graph grounding has no parameter types or project
assets to work with here. Packs are not scored.

<!-- VECTORS:BEGIN -->
### Test: 120 requests, names-only catalog

| | BM25 | Vectors | BM25 + vectors | Vectors minus BM25 (95% interval) | BM25 + vectors minus BM25 (95% interval) |
|---|---:|---:|---:|---:|---:|
| Right tool first | 10.8% | 13.3% | 18.3% | +2.5 (-4.2 to +9.2) | +7.5 (+1.7 to +14.2) |
| Right tool in the first 5 | 30.8% | 28.3% | 32.5% | -2.5 (-10.0 to +5.0) | +1.7 (-2.5 to +6.7) |
| Right tool in the first 10 | 38.3% | 35.0% | 40.8% | -3.3 (-10.8 to +4.2) | +2.5 (-3.3 to +8.3) |
| Mean reciprocal rank | 0.209 | 0.201 | 0.258 | -0.7 (-6.2 to +5.0) | +4.9 (+1.1 to +8.9) |
| All needed tools in the first 10 | 18.3% | 17.5% | 19.2% | -0.8 (-5.0 to +3.3) | +0.8 (-2.5 to +4.2) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Right tool first | 16.7% | 26.7% | +10.0 (+3.3 to +17.5) |
| Right tool in the first 5 | 45.0% | 40.8% | -4.2 (-10.0 to +1.7) |
| Right tool in the first 10 | 51.7% | 51.7% | +0.0 (-5.8 to +6.7) |
| Mean reciprocal rank | 0.295 | 0.351 | +5.5 (+0.9 to +10.3) |
| All needed tools in the first 10 | 25.0% | 25.8% | +0.8 (-4.2 to +5.8) |

Median milliseconds to rank one request in a warm process: BM25 3.1, Vectors 7.8, BM25 + vectors 9.6. Of a vector ranking, embedding the request takes 2.7 and the index search 2.0. The index holds 1,872 vectors of 384 dimensions in 3.5 MB, next to a graph of 1.7 MB; building it took 2 s and loading the model 214 ms.

### Fresh: 66 requests, names-only catalog

| | BM25 | Vectors | BM25 + vectors | Vectors minus BM25 (95% interval) | BM25 + vectors minus BM25 (95% interval) |
|---|---:|---:|---:|---:|---:|
| Right tool first | 15.2% | 13.6% | 18.2% | -1.5 (-9.1 to +6.1) | +3.0 (-6.1 to +12.1) |
| Right tool in the first 5 | 25.8% | 25.8% | 31.8% | +0.0 (-10.6 to +9.1) | +6.1 (-3.0 to +15.2) |
| Right tool in the first 10 | 33.3% | 28.8% | 34.8% | -4.5 (-15.2 to +6.1) | +1.5 (-7.6 to +10.6) |
| Mean reciprocal rank | 0.213 | 0.186 | 0.246 | -2.7 (-9.7 to +4.5) | +3.4 (-4.4 to +10.7) |
| All needed tools in the first 10 | 16.7% | 13.6% | 18.2% | -3.0 (-12.1 to +6.1) | +1.5 (-7.6 to +9.1) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Right tool first | 16.7% | 22.7% | +6.1 (-3.0 to +15.2) |
| Right tool in the first 5 | 40.9% | 39.4% | -1.5 (-7.6 to +3.0) |
| Right tool in the first 10 | 50.0% | 43.9% | -6.1 (-15.2 to +1.5) |
| Mean reciprocal rank | 0.280 | 0.306 | +2.6 (-3.8 to +8.7) |
| All needed tools in the first 10 | 27.3% | 24.2% | -3.0 (-7.6 to +0.0) |

Median milliseconds to rank one request in a warm process: BM25 1.7, Vectors 6.7, BM25 + vectors 8.2. Of a vector ranking, embedding the request takes 3.0 and the index search 1.8. The index holds 1,872 vectors of 384 dimensions in 3.5 MB, next to a graph of 1.7 MB; building it took 2 s and loading the model 233 ms.

### Dev: 120 requests, names-only catalog

| | BM25 | Vectors | BM25 + vectors | Vectors minus BM25 (95% interval) | BM25 + vectors minus BM25 (95% interval) |
|---|---:|---:|---:|---:|---:|
| Right tool first | 12.5% | 12.5% | 15.0% | +0.0 (-6.7 to +6.7) | +2.5 (-3.3 to +8.3) |
| Right tool in the first 5 | 27.5% | 29.2% | 35.0% | +1.7 (-5.8 to +9.2) | +7.5 (+0.0 to +15.0) |
| Right tool in the first 10 | 40.0% | 35.8% | 40.0% | -4.2 (-12.5 to +4.2) | +0.0 (-7.5 to +7.5) |
| Mean reciprocal rank | 0.205 | 0.205 | 0.245 | +0.1 (-5.0 to +5.2) | +4.1 (-0.0 to +8.4) |
| All needed tools in the first 10 | 20.0% | 19.2% | 22.5% | -0.8 (-7.5 to +5.8) | +2.5 (-4.2 to +9.2) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Right tool first | 26.7% | 22.5% | -4.2 (-9.2 to +0.8) |
| Right tool in the first 5 | 47.5% | 48.3% | +0.8 (-5.8 to +7.5) |
| Right tool in the first 10 | 53.3% | 56.7% | +3.3 (-2.5 to +9.2) |
| Mean reciprocal rank | 0.368 | 0.341 | -2.7 (-6.8 to +1.1) |
| All needed tools in the first 10 | 30.8% | 30.8% | +0.0 (-5.8 to +5.0) |

Median milliseconds to rank one request in a warm process: BM25 2.9, Vectors 7.5, BM25 + vectors 8.6. Of a vector ranking, embedding the request takes 2.6 and the index search 1.9. The index holds 1,872 vectors of 384 dimensions in 3.5 MB, next to a graph of 1.7 MB; building it took 2 s and loading the model 235 ms.
<!-- VECTORS:END -->

Differences are in percentage points (for the mean reciprocal rank, in hundredths), paired by
request, with 95% bootstrap intervals. Nothing is corrected for looking at several measures, so
one interval that excludes zero is a hint and not proof.

### How to read them

- **What was tuned on what.** The text that is embedded, the way of blending and its weight were
  chosen on dev. The code was then committed, and test and fresh were scored with it. The router's
  rows were added to the benchmark after that first scoring; nothing that ranks changed, and the
  other rows came out the same. The session that wrote this did not open either file. Both splits had been published before, so by
  the rule in [evals/README.md](../evals/README.md#publishing-ends-held-out-status) these are
  development results, not held-out ones.
- **What it costs.** A blended ranking takes a few milliseconds more than BM25, for embedding the
  request and searching the index. Starting the process costs more than that: loading the model happens once
  per process, which is why the prompt hook, a new process per prompt, does not use it. Timings
  are from one Linux machine with four CPU cores.
- **One model.** Only `all-MiniLM-L6-v2` was tried. A stronger model, or a reranker over the
  blended list, may do better; neither was measured.
- **Retrieval only.** No language model was called. Whether an agent finishes more tasks, or
  finishes them with less context, would take the end-to-end pilot with a setup that uses the
  blend.

### Repeat it

```
ucli bench vectors --eval evals/routing/dev.jsonl --split dev --out evals/results/vectors_names_dev.json
ucli bench vectors --eval evals/routing/test.jsonl --split test --out evals/results/vectors_names_test.json
ucli bench vectors --eval evals/routing/fresh.jsonl --split fresh --out evals/results/vectors_names_fresh.json
ucli bench vectors --doc docs/vector-search.md --result evals/results/vectors_names_test.json --result evals/results/vectors_names_fresh.json --result evals/results/vectors_names_dev.json
```

With an engine install, `--db <graph.db>` runs the same comparison on the engine's descriptions
and adds the full router, with and without vectors, and the packs each one builds. Write those
to `evals/results/vectors_engine_<split>.json` and list them first in the last command.
