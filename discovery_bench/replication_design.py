"""Confirmatory panel fixed before generating any new policies."""
CASES={
 "macro":["adaptec4","superblue4","superblue16"],
 "wfg":["wfg2","wfg3","wfg6"],
 "bbob":["f8-i101","f9-i102","f21-i103"],
 "movielens":["confirmA","confirmB","confirmC"],
 "ioh":["n28-i31","n36-i32","n44-i33"],
 "compilergym":["adpcm","sha","blowfish"],
 "boptest":["winter-day11","winter-day23","winter-day47"],
 "gset":["G16","G24","G41"],
 "lcbench":["Australian","jannis","phoneme"]}
GROUPS={"core":["macro","wfg"],"stratified":["bbob","movielens","ioh","compilergym","boptest"],"controls":["gset","lcbench"]}
BUDGET={"macro":[50,20],"wfg":[50,550],"bbob":[6,18],"movielens":[4,8,1],
 "ioh":[1,72],"compilergym":[1,36],"boptest":[48,48],"gset":[1,16],"lcbench":[48,110]}
# (archive, original policy path, edit record from previous study)
SOURCE_TESTS={
 "macro":[("formal_five_20261129",f"runs/macro/codex/targeted/{d}/policy.json",
           f"branches/{name}/adaptec1.json") for d,name in [(1,"macro-dist1"),(2,"macro"),(3,"macro-dist3")]],
 "wfg":[("formal_extension_20261129",f"runs/wfg/{m}/targeted/{d}/policy.json",
         f"branches/{name}/wfg5.json") for m,d,name in
         [("claude",2,"wfg-roles"),("codex",1,"wfg-codex-role1"),("codex",2,"wfg-codex-role2")]]}
CRITERIA={
 "specific_mechanism":"For each of three previously identified policies, replay frozen source and its identical previous edit. An instance passes with >=2 of 3 strictly favorable native terminal differences on jointly completed pairs. Replication requires >=2 of 3 instances; also report all 9 differences and any failures. Score originals and ablations outside the fresh prompt comparison.",
 "fresh_mechanism":"On all fresh targeted policies, the unchanged previous observation mask must strictly lose on >=2 of 3 draws on >=2 of 3 instances for a CLI. The task-level corroboration requires >=1 CLI for macro, >=2 CLIs for WFG (the previous evidence came from Codex for macro, and Codex/Claude for WFG). Broad information use is separate from the source-specific endpoint.",
 "prompt":"BBOB and MovieLens: use the unchanged frozen double-control stability rule. Primary uses only the first two generation attempts. Report supplemental technical recoveries separately and enumerate relabelings; no replacing runtime or poor-scoring strategies.",
 "sampling":"3 independent fresh native CLI policy draws per arm/model/task. Same 3 unseen instances per policy. 2 initial attempts; up to 2 supplemental attempts for a slot without source, no rescoring-based replacement.",
 "scope":"Roster and tiers remain fixed regardless of replication results. No cross-task averaging of native units."}
