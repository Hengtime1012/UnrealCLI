# Launch post (X)

Filled from the result files by `media/make_writeup.py`, like the write-up. Attach
`media/out/film.mp4` to the first post. Links go in the first reply, not in the post.
Post only after the repository is public with version 0.3.0 on its main branch and the
write-up is published: until then the links and the install command do not work.

## Post

Unreal Engine 5.9 Preview ships {{C.tools}} tools for AI agents.

With its own tool search, {{T.stock.read_discovery_share}} of what agents got back was the catalog.

UnrealCLI's gateway gives agents a short list of tools first: {{T.gateway.vs.tokens_cut}} less context added per task on {{T.tasks}} held-out tasks, {{L.gateway.vs.tokens_cut}} less in a {{L.size}}-task session.

## Reply 1 (links)

Open source (MIT), with the tasks, the checks and every result file:
https://github.com/Hengtime1012/UnrealCLI

The write-up, including what it does not show:
https://keoheng.com/projects/unrealcli

## Reply 2 (the first benchmark)

My first benchmark said the router was no better than BM25 text search plus a set of generic tools: {{R1.router.hit}} against {{R1.baseline.hit}} on {{R1.requests}} labeled requests.

Labels can't say what an agent does next, so I measured {{T.trials}} graded agent trials against Unreal's own tool search instead.

## Reply 3 (the result; attach media/out/pilot-tasks.png)

{{T.tasks}} held-out tasks, one per fresh session, {{T.model}}, each graded inside the editor ({{T.passed}} of {{T.trials}} passed).

Mean context a task adds, against Unreal's tool search:
gateway {{T.gateway.vs.tokens}} (lower on {{T.gateway.vs.tokens_lower_on}} of {{T.tasks}}), {{T.gateway.vs.cost}} in dollars
route call {{T.route.vs.tokens}}
prompt hook {{T.hook.vs.tokens}}, with {{T.hook.vs.calls_cut}} fewer tool calls

## Reply 4 (long sessions & surprises; attach media/out/pilot-long.png)

{{L.size}} tasks in a row? Smaller, but yes ({{L.each}} sessions each, all {{L.requests}} passed):
gateway {{L.gateway.vs.tokens}} context, {{L.gateway.vs.cost}} cost
prompt hook {{L.hook.vs.tokens}} context, {{L.hook.vs.cost}} cost

Two single-task surprises: a pinned {{C.tools}}-tool name map ({{T.map.vs.tokens}} context, noise) and instructed Python scripts ({{T.python.vs.cost}} cost).

## Reply 5 (live Claude Code case study)

Live {{LL.client}} case study: a {{LL.subsystems}}-subsystem task in UE {{LL.engine}} ({{LL.tools}} tools, all {{LL.stock.passed}}/{{LL.checks}} passed, N={{LL.runs}}, no interval) vs HTTP MCP:
gateway + hook: {{LL.gateway_hook.vs.tokens}} context, {{LL.gateway_hook.vs.cost}} cost ({{LL.stock.cost}} -> {{LL.gateway_hook.cost}}), {{LL.gateway_hook.vs.seconds}} time
gateway alone: {{LL.gateway.vs.tokens}} context, {{LL.gateway.vs.cost}} cost ({{LL.gateway.cost}}), {{LL.gateway.vs.seconds}} time

## Reply 6 (limits & what would make it redundant)

Limits: 1 model, 1 small project, 1 run each, AI-written tasks, list prices, find_tools hint not isolated. UE 5.9 is a Preview; Experimental Semantic Search was not compared.

If Epic's tool search gets a search by query that knows your project, I will happily delete this.

## Shorter post (alternative)

{{C.tools}} agent tools ship with the Unreal Engine 5.9 Preview. With its tool search, {{T.stock.read_discovery_share}} of what came back was the catalog.

UnrealCLI searches first: its gateway cut the context a task adds by {{T.gateway.vs.tokens_cut}} on {{T.tasks}} held-out tasks, and by {{L.gateway.vs.tokens_cut}} over a {{L.size}}-task session. Open source.
