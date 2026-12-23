# Vector search

BM25 finds a tool when the request and the tool share words. Vector search compares what they
mean: a small embedding model turns each tool and each request into a vector, and the tools
whose vectors point the same way as the request's come first. UnrealCLI can use it alone, blended
with BM25, or inside the full router. It is an optional extra and off unless asked for: the prompt
hook, the gateway and the editor plugin do not use it, and the core still needs nothing but
Python.

**What the measurements say, in short: a mixed result, which is why it stays off.** On the
engine's own tool descriptions, vectors by themselves did not clearly beat BM25 on any split.
Blended with BM25 they put the right tool first more often on dev and test. Inside the full router
they did so on test, but on dev and fresh the right tool fell out of the first few places more
often, and the pack a model would get held a right tool less often on every split. On test and
fresh that last difference is within chance; on dev it is not. Agents were not tested.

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
   It reads up to 256 word pieces; a longer text is cut, which happens to 8 of the 1,872 tools.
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
the text match swapped and everything else the same. It was run on two catalogs.

## Results on the engine's descriptions

This is the catalog the router really reads: the graph of an Unreal Engine 5.9 install, 1,872
tools, 1,847 of them with a description. The tables are what the command printed, copied here as
they were. **The result files behind them are not in this repository yet**, so unlike the other
tables in these docs no test ties these to a file.

### Test: 120 requests, engine catalog, `5.9.0-60738873+++UE5+Release-5.9`

| | BM25 | Vectors | BM25 + vectors | Vectors minus BM25 (95% interval) | BM25 + vectors minus BM25 (95% interval) |
|---|---:|---:|---:|---:|---:|
| Right tool first | 10.0% | 16.7% | 17.5% | +6.7 (+0.0 to +13.3) | +7.5 (+2.5 to +13.3) |
| Right tool in the first 5 | 28.3% | 30.0% | 34.2% | +1.7 (-5.8 to +9.2) | +5.8 (-0.8 to +13.3) |
| Right tool in the first 10 | 42.5% | 35.8% | 40.8% | -6.7 (-15.0 to +0.8) | -1.7 (-10.0 to +5.8) |
| Mean reciprocal rank | 0.189 | 0.230 | 0.260 | +4.1 (-1.9 to +10.3) | +7.1 (+2.3 to +12.0) |
| All needed tools in the first 10 | 21.7% | 19.2% | 20.8% | -2.5 (-8.3 to +2.5) | -0.8 (-5.8 to +4.2) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Right tool first | 18.3% | 27.5% | +9.2 (+3.3 to +15.8) |
| Right tool in the first 5 | 42.5% | 50.0% | +7.5 (+0.8 to +14.2) |
| Right tool in the first 10 | 53.3% | 55.8% | +2.5 (-1.7 to +7.5) |
| Mean reciprocal rank | 0.310 | 0.368 | +5.8 (+1.2 to +10.6) |
| All needed tools in the first 10 | 25.0% | 28.3% | +3.3 (-0.8 to +8.3) |

| | BM25 + generic tools | Vectors + generic tools | BM25 + vectors + generic tools | Vectors + generic tools minus BM25 + generic tools (95% interval) | BM25 + vectors + generic tools minus BM25 + generic tools (95% interval) |
|---|---:|---:|---:|---:|---:|
| Pack hit | 60.0% | 56.7% | 61.7% | -3.3 (-10.0 to +2.5) | +1.7 (-3.3 to +6.7) |
| Pack complete | 33.3% | 32.5% | 35.0% | -0.8 (-5.8 to +4.2) | +1.7 (-2.5 to +5.8) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Pack hit | 63.3% | 60.0% | -3.3 (-8.3 to +0.8) |
| Pack complete | 34.2% | 34.2% | +0.0 (-5.0 to +4.2) |

Mean pack characters: BM25 2,993, Vectors 2,924, BM25 + vectors 2,889, Router 3,221, Router + vectors 3,180.

Median milliseconds to rank one request in a warm process: BM25 20.7, Vectors 19.3, BM25 + vectors 37.9. Of a vector ranking, embedding the request takes 3.2 and the index search 4.2. The index holds 1,872 vectors of 384 dimensions in 3.5 MB, next to a graph of 8.0 MB; building it took 12 s and loading the model 484 ms.

### Fresh: 66 requests, engine catalog, `5.9.0-60738873+++UE5+Release-5.9`

| | BM25 | Vectors | BM25 + vectors | Vectors minus BM25 (95% interval) | BM25 + vectors minus BM25 (95% interval) |
|---|---:|---:|---:|---:|---:|
| Right tool first | 15.2% | 13.6% | 16.7% | -1.5 (-9.1 to +6.1) | +1.5 (-6.1 to +9.1) |
| Right tool in the first 5 | 24.2% | 19.7% | 24.2% | -4.5 (-12.1 to +3.0) | +0.0 (-7.6 to +7.6) |
| Right tool in the first 10 | 31.8% | 24.2% | 27.3% | -7.6 (-18.2 to +3.0) | -4.5 (-15.2 to +4.5) |
| Mean reciprocal rank | 0.202 | 0.176 | 0.221 | -2.6 (-9.5 to +4.0) | +1.9 (-4.3 to +8.4) |
| All needed tools in the first 10 | 18.2% | 10.6% | 15.2% | -7.6 (-16.7 to +0.0) | -3.0 (-10.6 to +4.5) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Right tool first | 15.2% | 19.7% | +4.5 (-3.0 to +12.1) |
| Right tool in the first 5 | 47.0% | 39.4% | -7.6 (-16.7 to +1.5) |
| Right tool in the first 10 | 56.1% | 47.0% | -9.1 (-18.2 to -1.5) |
| Mean reciprocal rank | 0.270 | 0.296 | +2.6 (-3.3 to +8.9) |
| All needed tools in the first 10 | 30.3% | 25.8% | -4.5 (-10.6 to +0.0) |

| | BM25 + generic tools | Vectors + generic tools | BM25 + vectors + generic tools | Vectors + generic tools minus BM25 + generic tools (95% interval) | BM25 + vectors + generic tools minus BM25 + generic tools (95% interval) |
|---|---:|---:|---:|---:|---:|
| Pack hit | 57.6% | 59.1% | 59.1% | +1.5 (-4.5 to +7.6) | +1.5 (-3.0 to +6.1) |
| Pack complete | 33.3% | 31.8% | 31.8% | -1.5 (-6.1 to +3.0) | -1.5 (-4.5 to +0.0) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Pack hit | 59.1% | 57.6% | -1.5 (-9.1 to +6.1) |
| Pack complete | 40.9% | 34.8% | -6.1 (-13.6 to +1.5) |

Mean pack characters: BM25 3,153, Vectors 2,995, BM25 + vectors 3,042, Router 3,378, Router + vectors 3,316.

Median milliseconds to rank one request in a warm process: BM25 28.5, Vectors 25.3, BM25 + vectors 37.1. Of a vector ranking, embedding the request takes 3.3 and the index search 5.7. The index holds 1,872 vectors of 384 dimensions in 3.5 MB, next to a graph of 8.0 MB; building it took 13 s and loading the model 432 ms.

### Dev: 120 requests, engine catalog, `5.9.0-60738873+++UE5+Release-5.9`

| | BM25 | Vectors | BM25 + vectors | Vectors minus BM25 (95% interval) | BM25 + vectors minus BM25 (95% interval) |
|---|---:|---:|---:|---:|---:|
| Right tool first | 10.0% | 13.3% | 16.7% | +3.3 (-2.5 to +10.0) | +6.7 (+1.7 to +12.5) |
| Right tool in the first 5 | 29.2% | 25.8% | 30.0% | -3.3 (-10.8 to +4.2) | +0.8 (-5.0 to +6.7) |
| Right tool in the first 10 | 35.8% | 30.8% | 39.2% | -5.0 (-11.7 to +1.7) | +3.3 (-1.7 to +8.3) |
| Mean reciprocal rank | 0.180 | 0.199 | 0.239 | +1.8 (-3.0 to +7.1) | +5.8 (+1.5 to +10.3) |
| All needed tools in the first 10 | 23.3% | 19.2% | 22.5% | -4.2 (-9.2 to +0.0) | -0.8 (-4.2 to +1.7) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Right tool first | 25.8% | 26.7% | +0.8 (-5.8 to +8.3) |
| Right tool in the first 5 | 50.0% | 41.7% | -8.3 (-15.8 to -1.7) |
| Right tool in the first 10 | 59.2% | 55.8% | -3.3 (-10.0 to +3.3) |
| Mean reciprocal rank | 0.365 | 0.357 | -0.8 (-6.0 to +4.4) |
| All needed tools in the first 10 | 35.0% | 30.8% | -4.2 (-10.0 to +1.7) |

| | BM25 + generic tools | Vectors + generic tools | BM25 + vectors + generic tools | Vectors + generic tools minus BM25 + generic tools (95% interval) | BM25 + vectors + generic tools minus BM25 + generic tools (95% interval) |
|---|---:|---:|---:|---:|---:|
| Pack hit | 74.2% | 68.3% | 73.3% | -5.8 (-11.7 to +0.0) | -0.8 (-5.0 to +3.3) |
| Pack complete | 40.0% | 33.3% | 39.2% | -6.7 (-12.5 to -1.7) | -0.8 (-5.0 to +2.5) |

| | Router | Router + vectors | Router + vectors minus Router (95% interval) |
|---|---:|---:|---:|
| Pack hit | 80.0% | 74.2% | -5.8 (-10.0 to -1.7) |
| Pack complete | 48.3% | 40.8% | -7.5 (-14.2 to -1.7) |

Mean pack characters: BM25 2,899, Vectors 2,847, BM25 + vectors 2,886, Router 3,235, Router + vectors 3,292.

Median milliseconds to rank one request in a warm process: BM25 13.5, Vectors 14.5, BM25 + vectors 27.2. Of a vector ranking, embedding the request takes 2.5 and the index search 3.4. The index holds 1,872 vectors of 384 dimensions in 3.5 MB, next to a graph of 8.0 MB; building it took 14 s and loading the model 537 ms.

What to keep in mind:

- **Vectors alone never clearly beat BM25.** In the first ten they were behind on all three splits,
  each time within chance.
- **The gain is at first place, and the pack pays for it.** With vectors in the router, the pack
  held a right tool less often on every split. On dev, where the router's rules were tuned, that
  loss is larger than chance would explain.
- **Many comparisons.** First place and first ten alone make 18 paired differences over the three
  splits. None would pass a strict correction for that many.
- **Not a blind test.** Nothing was tuned on these runs, but test and fresh had been published and
  scored before.
- **One request apart from the published router.** The plain router scores one request lower at
  first place here than in [benchmarks.md](benchmarks.md) on dev and on fresh. This graph was built
  about five hours before the published one, which is a likely cause that nobody confirmed. Both
  router columns read the same graph, so the comparison between them is fair.
- **Timings are rough.** They are from one Windows PC that was doing other work at the time. A
  second run gave the same scores.

## Results on tool names alone

The tables below use a **names-only catalog**: the real names of the engine's tools and no other
text, because descriptions are Epic's and cannot be published. That makes the run repeatable by
anyone, without an engine, but it is a poorer catalog than the one the router reads. **Compare
these numbers with each other, not with the tables above or in
[benchmarks.md](benchmarks.md).** The full router is ranked as well, with its
vocabulary, but its graph grounding has no parameter types or project assets to work with here. Packs are not scored.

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

In all the tables, differences are in percentage points (for the mean reciprocal rank, in hundredths), paired by
request, with 95% bootstrap intervals. Nothing is corrected for looking at several measures, so
one interval that excludes zero is a hint and not proof.

## How to read the results

- **What was tuned on what.** The text that is embedded, the way of blending and its weight were
  chosen on dev. The code was then committed, and test and fresh were scored with it. The router's
  rows were added to the benchmark after that first scoring; nothing that ranks changed, and the
  other rows came out the same. The runs on the engine's descriptions came last, with the code
  unchanged. The session that wrote this did not open either file. Both splits had been published
  before, so by
  the rule in [evals/README.md](../evals/README.md#publishing-ends-held-out-status) these are
  development results, not held-out ones.
- **What it costs.** Embedding a request and searching the index take a few milliseconds each.
  Starting the process costs more than that: loading the model happens once per process, which is
  why the prompt hook, a new process per prompt, does not use it. The
  names-only timings are from one Linux machine with four CPU cores.
- **One model.** Only `all-MiniLM-L6-v2` was tried. A stronger model, or a reranker over the
  blended list, may do better; neither was measured.
- **Retrieval only.** No language model was called. Whether an agent finishes more tasks, or
  finishes them with less context, would take the end-to-end pilot with a setup that uses the
  blend.

## Repeat it

```
ucli bench vectors --eval evals/routing/dev.jsonl --split dev --out evals/results/vectors_names_dev.json
ucli bench vectors --eval evals/routing/test.jsonl --split test --out evals/results/vectors_names_test.json
ucli bench vectors --eval evals/routing/fresh.jsonl --split fresh --out evals/results/vectors_names_fresh.json
ucli bench vectors --doc docs/vector-search.md --result evals/results/vectors_names_test.json --result evals/results/vectors_names_fresh.json --result evals/results/vectors_names_dev.json
```

With an engine install, `--db <graph.db>` runs the same comparison on the engine's descriptions
and also scores the packs each arm builds. Write those to
`evals/results/vectors_engine_<split>.json`, list them first in the last command, and take out the
copied tables above: the generated block then shows them, and a test keeps them true.
