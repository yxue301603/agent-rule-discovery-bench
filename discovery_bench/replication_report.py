"""Write the replication report from native scores and frozen hypothesis decisions."""
from collections import Counter
from formal_five import ARMS, CASES, MODELS, OUT
from replication_evidence import rows
from seven_pilot import read

N={"macro":"宏布局","wfg":"WFG","bbob":"BBOB","movielens":"MovieLens","ioh":"IOH",
   "compilergym":"CompilerGym","boptest":"BOPTEST","gset":"Gset 派生图","lcbench":"LCBench"}
M={"claude":"Claude","codex":"Codex","dsh":"DSH"}
budgets={"macro":"50 个已评分布局＋20 次提交","wfg":"50 个点＋11 批 × 50 个点","bbob":"6 个点＋18 次查询",
 "movielens":"4 个已知评分＋8 次询问＋1 次前十排序","ioh":"1 个已评分串＋72 次查询","compilergym":"原程序计数＋36 次 pass 应用",
 "boptest":"预热 48 步＋48 个半小时控制步","gset":"1 个初始割＋16 次提交","lcbench":"12 个配置各 4 个 epoch＋110 个增量 epoch"}
def table(head,records):
    return "\n".join("| "+" | ".join(map(str,r))+" |" for r in [head,["---"]*len(head),*records])
def flag(x): return "达到" if x else "未达到"
def names(ls): return "、".join(M[m] for m in ls) or "无"
def wtl(c): return "/".join(str(c[k]) for k in ("win","tie","loss"))
def f(v): return f"{float(v):,.5g}" if v not in (None,"") else "—"
def join(items): return "、".join(items) or "无"
def main():
    ep=rows("episodes.csv")
    draws=rows("draws.csv")
    primary=[r for r in ep if r["arm"]!="masked"]
    original=[r for r in primary if r["recovery"]=="False"]
    summary=read(OUT/"summary.json")
    orig=[r for r in summary if r["scope"]=="original"]
    ends=read(OUT/"confirmatory_endpoints.json")
    E=ends["original"]
    sup=ends["with_recovery"]
    prev=read(OUT.parent/"formal_extension_20261129/ten_summary.json")
    perm=read(OUT/"pairing_sensitivity.json")
    records=rows("source_pairs.csv")
    cmp=rows("comparisons.csv")
    by_case={(r["task"],r["case"],r["model"],r["contrast"]):r for r in cmp if r["scope"]=="original"}
    signed=lambda x:float(x["favorable_delta"]) if x["favorable_delta"] else 0
    counts={t:sum(signed(r)>0 for r in records if r["task"]==t) for t in ("macro","wfg")}
    good=lambda rs:sum(bool(r["score"]) for r in rs)
    received=sum(r["generated"]=="True" for r in draws)
    first=sum(r["primary_failed"]=="False" for r in draws)
    parts=["# 九项规律发现评测的留出复现",
    f"**按预先固定的判据，宏布局的距离特征{flag(E['macro']['source_pass'])}复现标准，WFG 的变量分工{flag(E['wfg']['source_pass'])}复现标准。** 在三份旧策略、三个新实例的九个位置中，两项分别有 {counts['macro']}、{counts['wfg']} 个严格正收益。对新生成的策略，BBOB {flag(E['bbob']['prompt_pass'])}跨 CLI 的定向提示提分标准，MovieLens {flag(E['movielens']['prompt_pass'])}。本轮沿用九项名单，按预定分层解释结果。",
    "<!-- report:metrics -->\n"+table(["指标","值","口径"],[["冻结任务","9","2 项核心、5 项分层、2 项对照"],["新策略",f"{received}/243","每任务三个 CLI、三种提示、每组三次独立生成"],["原协议合法终点",f"{good(original)}/729","两次生成尝试内，失败保留在分母"],["同策略重放","243＋36","243 个新策略反馈消融位置，另加 18 对旧源码迁移的 36 局"]]),
    "## 冻结的任务、实例和成功标准",
    table(["层级","任务","三个实例","每实例环境预算"],[[("核心" if t in ("macro","wfg") else "对照" if t in ("gset","lcbench") else "分层"),N[t],join(cs),budgets[t]] for t,cs in CASES.items()]),
    "三组共享起点、预算和评分器。纯做题只看题面；通用组再收到寻找、检验并利用可重复关系的提醒；定向组收到原任务的探索方向，自行决定实现。与上一轮相同，模型通过原生 CLI 独立编写策略，再在三个实例上分别运行，JavaScript 每步 2 秒、内存 128 MiB。统一了公共提示里留出实例的描述为三局。token 数、内部计算候选数和事后审计均不计作环境查询。",
    "宏布局与 WFG 预先锁定了六份旧代码及其原始修改。每实例至少两份代码保留机制时严格胜出，且至少两个实例满足，记为具体机制复现。另看新定向代码能否使用历史反馈：某 CLI 至少在两个实例上有至少两次真实反馈优于干预反馈；宏布局需至少一个 CLI、WFG 需至少两个 CLI 达标。该干预测信息利用，无法单独确定新代码使用了哪一种公式。",
    "BBOB、MovieLens 沿用上一轮双对照门槛。同 CLI、同实例，定向对纯做题、定向对通用都须至少两对合法，且两组配对收益中位数均严格为正。一个 CLI 至少两个实例过线，一项任务至少两个 CLI 过线。冻结的主要结论采用原协议两次生成尝试，技术补采另列。程序报错、非法动作、未取得可评分终点均保留，胜平负只计有两个合法终点的配对。[冻结协议](protocol.json) · [九项名单与判据脚本](../replication_design.py)",
    "查重覆盖了此前规律发现实验和旧项目档案。Gset 官方原图均已出现在更早的 selector-release 运行中。初版列出的 G16、G24、G41 因此只作为父图。在审阅其本轮成绩前追加实例修订：分别按固定种子抽取 90% 顶点，保留诱导边和原权重，使用相同策略重新评估，只统计这些派生图。其余八项、四个重点判据、预算与提示均沿用冻结版本。MovieLens 先排除前两轮的 25 名用户；LCBench 按新种子为每个数据集取 12 个配置。WFG 本轮使用三个不同的函数族，BBOB 则保留函数族并更换实例编号。[Gset 修订及图指纹](gset_amendment.json) · [公开原图库](https://web.stanford.edu/~yyye/yyye/Gset/) · [电路来源校验](circuit_hashes.json)",
    "## 两个核心任务的具体机制",
    "源代码消融沿用上轮已定位的运算。宏布局只关闭学到的宏块间距离特征；WFG 按上轮同一操作错配策略拟合的变量角色。每一对从同一初始观测和随机种子重新开始。下表各列按上方列出的三个实例排列，正数表示保留该机制更好。宏布局单位为 HPWL，WFG 为超体积。"]
    body=[]
    for t in ("macro","wfg"):
        for b in dict.fromkeys(r["branch"] for r in records if r["task"]==t):
            rs=[next(r for r in records if (r["task"],r["branch"],r["case"])==(t,b,c)) for c in CASES[t]]
            body.append([N[t],b,*[f(r["favorable_delta"]) for r in rs],sum(signed(r)>0 for r in rs)])
    parts.extend([table(["任务","旧策略与修改","实例一","实例二","实例三","严格胜出"],body),
        table(["任务","旧源码过线实例","新策略反馈过线 CLI（原）","新反馈判据（原）","新反馈判据（含补）"],[
         [N[t],join(E[t]["passing_source_cases"]),names(E[t]["fresh_feedback_models"]),flag(E[t]["fresh_feedback_pass"]),flag(sup[t]["fresh_feedback_pass"])] for t in ("macro","wfg")]),
        "上轮宏布局的九对距离特征消融为 9 胜；WFG 在 WFG7、WFG8 上六对全胜，在 WFG5 上一胜两负。新结果必须结合实例看。同一源码迁移能验证已有运算的效用；新代码的反馈干预能验证程序对当前实例信息的依赖。两项证据单独列出。[原始与消融后的分数、相对收益及动作变化](source_pairs.csv) · [逐步重放](transfer/)",
        "## 两项定向提示的独立复核"])
    body=[]
    for t in ("bbob","movielens"):
        for scope in ("original","with_recovery"):
            r=next(z for z in perm if z["scope"]==scope and z["task"]==t)
            last=sum(z["passing_cases"]>=2 for z in prev if z["scope"]==scope and z["task"]==t)
            body.append([N[t],"原协议" if scope=="original" else "含技术补采",f"{last}/3",names(ends[scope][t]["prompt_models"]),flag(ends[scope][t]["prompt_pass"]),f"{100*r['qualifying_relabellings']/r['total_relabellings']:.1f}%"])
    parts.extend([table(["任务","口径","上轮过线 CLI 数","本轮过线 CLI","本轮双对照结论","重排后过线占比"],body),
     "**MovieLens 按主口径复现，结论对补采和配对敏感。** 原协议里 Claude 与 Codex 在用户 B、C 上过线。Codex 当时每人有两份可配对定向策略；补齐第三份后，用户 C 的定向对通用 NDCG@10 配对中位收益由 +0.0794 变为 −0.0586，最终仅 Claude 过线。用户 C 的 24 份原协议合法策略里也只有一份超过公共均分推荐。BBOB 在原配对和补采配对下均没有 CLI 过线。每项三个实例不支持跨用户或跨函数的普遍提分结论。",
     "重排时将每份策略的三个实例成绩绑在一起，穷举两个独立对照的重复编号。该比例反映结果对编号的敏感性。每组三次独立生成，仅支持对本批留出实例作判断。",
     table(["任务","CLI","定向同时胜过两对照的实例（原）","定对纯 胜/平/负","定对通 胜/平/负"],[
     [N[r["task"]],M[r["model"]],join([c for c in CASES[r["task"]] if by_case[r["task"],c,r["model"],"targeted-direct"]["positive_for_both_controls"]=="True"]),wtl(r["contrasts"]["direct"]),wtl(r["contrasts"]["generic"])] for r in orig if r["task"] in ("bbob","movielens")]),
     "MovieLens 额外用公共影片均分直接推荐。按相同用户的真实评分计算 NDCG@10，与 27 个主测位置分别比较：",
     table(["用户","公共均分 NDCG","策略严格胜出 / 持平 / 合法"],[[r["case"],f(r["public_mean"]),f"{r['wins']} / {r['ties']} / {r['valid']}"] for r in rows("movie_baseline.csv") if r["scope"]=="original"]),
     "## 九项全量成绩",
     f"两次生成尝试内收到 {first}/243 份策略，补采后为 {received}/243。原协议有 {good(original)}/729 个合法终点，含补采有 {good(primary)}/729 个。三种条件各有 243 个主测位置，每个任务每个条件有 27 个。下图按原协议列合法数。各任务的原始指标量纲不同，未做总分平均。",
     "<!-- report:table coverage -->\n"+table(["任务","纯做题","通用提示","定向提示"],[[N[t],*[good([r for r in original if r["task"]==t and r["arm"]==a]) for a in ARMS]] for t in CASES]),
     '```report-chart\n{"type":"bar","title":"各任务各条件合法终点（满额 27）","table":"coverage","label":"任务","values":["纯做题","通用提示","定向提示"],"unit":"局"}\n```',
     table(["任务","原协议合法 / 81","定对纯 胜/平/负","定对通 胜/平/负","真反馈对干预 胜/平/负"],[[N[t],good([r for r in original if r["task"]==t]),*[wtl(Counter({k:sum(r["contrasts"][a][k] for r in orig if r["task"]==t) for k in ("win","tie","loss")})) for a in ("direct","generic","masked")]] for t in CASES]),
     "每一份合法终点都通过独立重交动作核对。每个实例另核实所有收到的轨迹起点指纹一致；合法完成时剩余查询预算均为零。[原单位成绩中位数及有效重复](native_scores.csv) · [逐局成绩、失败及轨迹](episodes.csv) · [逐 CLI 与实例的配对统计](comparisons.csv) · [起点与预算核查](budget_audit.csv) · [四项冻结判定](confirmatory_endpoints.json)",
     "复核时使用 `FORMAL_PANEL=replication-final`，运行 [formal_results.py](../formal_results.py)、[formal_pairing.py](../formal_pairing.py) 和 [replication_evidence.py](../replication_evidence.py)。原策略与具体分支由 [replication_source.py](../replication_source.py) 配对回放；新抽取策略保存在 [runs](runs/)。"])
    parts.extend(["## 核心任务新策略的反馈利用",
      table(["任务","CLI","达标实例数 / 3","真反馈对干预 胜/平/负","仅真反馈有效 / 仅干预有效 / 双方失败"],
            [[N[r["task"]],M[r["model"]],r["information_cases"],wtl(r["contrasts"]["masked"]),
              "/".join(str(r["contrasts"]["masked"][k]) for k in ("win_missing","loss_missing","both_missing"))]
             for r in orig if r["task"] in ("macro","wfg")]),
      "## BBOB、MovieLens 的原单位提分幅度",
      "每格是原协议下同模型、同实例、同生成编号且双方均取得合法终点的定向组配对收益中位数；括号为合法配对数，满额 3。正数始终有利于定向组。在 BBOB 上用对照目标减定向目标，在推荐上用定向 NDCG@10 减对照。",
      table(["任务","实例","CLI","定向对纯做题","定向对通用"],[
       [N[t],c,M[m],*[next(f"{f(z['median_gain'])}（{z['joint']}）" for z in cmp if
        (z["scope"],z["task"],z["case"],z["model"],z["contrast"])==("original",t,c,m,"targeted-"+a)) for a in ("direct","generic")]]
       for t in ("bbob","movielens") for c in CASES[t] for m in MODELS])])
    identity=read(OUT/"holdout_identities.json")
    parts.extend(["## 冻结记录与复现入口",
                  "本轮三套原生 CLI 请求的模型标识分别为 Claude Code 的 `claude-opus-5-5`、Codex 的 `gpt-6.1-sol` 和 DSH 的 `deepseek-v4.1-flash-1017`。新代码使用各自独立的会话与临时工作目录，每份策略的提示与模型标识在评分前核对。",
                  f"初版机器协议的 SHA-256 为 `{identity['protocol_sha256']}`。采样前已将九项名单、题面、预算、实例种子、主判据、最大生成尝试和旧源码编辑位置写入该文件。Gset 的追加修订摘要为 `{identity['gset_amendment_sha256']}`。旧图轨迹留存，汇总脚本只按修订后的实例名取数。[实例与策略指纹清单](holdout_identities.json) · [评分入口](../formal_five.py)"])
    timing=OUT/"timing_check/wfg"
    if timing.is_dir():
        slow=[]
        for r in records:
            if r["task"]!="wfg": continue
            a,b=[read(timing/r["branch"]/(r["case"]+"-"+label+".json")) for label in ("intact","ablated")]
            x,y=a["score"],b["score"]
            slow.append([r["branch"],r["case"],f(r["favorable_delta"]),f(x-y if x is not None and y is not None else None),a["status"]+" / "+b["status"]])
        parts.extend(["## WFG 超时的额外核查","在 CLI 生成与主测全部结束后，独占本轮评分队列，按同一 2 秒时限、种子与代码重新执行全部 9 对 WFG 源码消融。两对首轮因超时缺失的比较均完成。WFG2、WFG3、WFG6 分别有 3、2、1 份策略从原变量分工受益，总计 6/9；按同一数值门槛，单独重放有两个函数过线，主测只有 WFG2 过线。这说明具体机制结论对运行时条件敏感。该核查在看见超时后追加，冻结的主要判定保留首次执行结果。正值为保留变量分工的收益。",
                     table(["源码修改","实例","首轮收益","单独重放收益","重放状态 原/改"],slow)])
    if (OUT/"fresh_edits").is_dir():
        extra=[]
        for task in ("macro","wfg"):
            for c in CASES[task]:
                a,b=[read(OUT/"fresh_edits"/task/(c+"-"+label+".json")) for label in ("intact","ablated")]
                x,y=a["score"],b["score"]
                extra.append([N[task],c,f(x),f(y),f((y-x if task=="macro" else x-y) if x is not None and y is not None else None),
                              a["status"]+" / "+b["status"]])
        parts.extend(["## 新生成策略的探索性源码复核","取两个核心任务中新生成的 Codex 定向第 1 份代码。宏布局拟合每对宏块的曼哈顿距离，将这一输入特征置零后重新运行；WFG 根据多目标梯度在各维上的方向一致性安排重启幅度，将学到的变量标签循环移六位，保留其他拟合与候选搜索。这两份由任务和重复编号指定，样本很小；本节与冻结的旧源码迁移结论分开。",
                     table(["任务","实例","完整","消融","保留运算的收益","状态 原/改"],extra),
                     "这份新宏布局策略保留距离特征后三张电路两胜一负。新 WFG 策略虽显式利用估计的变量分工来安排搜索，保留原标签在三个函数上均略差于错配。结合新定向组真实反馈的收益，可以确认多个程序用到了与目标方向相关的信息；具体如何根据变量角色改变搜索，依然决定最终收益。",
                     "[新策略的精确替换](../replication_fresh_edits.py) · [输入标识、旧策略指纹](holdout_identities.json)"])
    (OUT/"九项冻结名单与新实例复现.md").write_text("\n\n".join(parts)+"\n",encoding="utf8")

if __name__=="__main__": main()
