"""Official cBench bitcode + CompilerGym LLVM, BOPTEST FMU and the NLE game engine."""
from functools import lru_cache
import os
from pathlib import Path
import subprocess

from seven_environments import BadAction, SEEDS

ASSETS=Path(os.environ.get("DISCOVERY_LINUX_ASSETS",Path(__file__).parent/"assets")).resolve()
PASSES=["mem2reg","sroa","instcombine","simplifycfg","early-cse","gvn","adce","reassociate","loop-rotate","dse","inline","globaldce"]


class Episode:
    def state(self):
        return dict(data=self.data,history=self.history,left=self.left)

    def close(self):
        pass


@lru_cache(maxsize=384)
def bitcode(case,seq):
    if not seq:
        return (ASSETS/(case+".bc")).read_bytes()
    return subprocess.run([str(ASSETS/"opt"),"-"+seq[-1],"-o","-","-"],input=bitcode(case,seq[:-1]),
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=10).stdout


@lru_cache(maxsize=1024)
def count(case,seq):
    from llvmlite import binding
    with binding.parse_bitcode(bitcode(case,seq)) as mod:
        return sum(1 for f in mod.functions for b in f.blocks for _ in b.instructions)


class Compiler(Episode):
    def __init__(self,case):
        self.case=case
        self.left=36
        self.data={"passes":PASSES}
        self.history=[{"x":[],"y":count(case,())}]

    def step(self,seq):
        if (not isinstance(seq,list) or not 1<=len(seq)<=min(6,self.left)
                or any(type(k)!=int or not 0<=k<len(PASSES) for k in seq)):
            raise BadAction("illegal sequence or insufficient pass budget")
        self.history.append({"x":seq,"y":count(self.case,tuple(PASSES[i] for i in seq))})
        self.left-=len(seq)

    def score(self):
        return min(r["y"] for r in self.history)

    def details(self):
        best=min(self.history,key=lambda r:r["y"])
        seq=tuple(PASSES[i] for i in best["x"])
        tested={tuple(r["x"]):r["y"] for r in self.history}
        paired=[(v,tested[k[::-1]]) for k,v in tested.items() if k<k[::-1] and k[::-1] in tested]
        return {"Oz":count(self.case,("Oz",)),"best_sequence":list(seq),
                "reversed_best_count":count(self.case,seq[::-1]),
                "both_orders_queried":len(paired),"both_orders_different":sum(a!=b for a,b in paired)}


class Thermal(Episode):
    def __init__(self,case):
        from fmpy.fmi2 import FMU2Slave
        import xml.etree.ElementTree as ET
        xml=ET.parse(ASSETS/"fmu/modelDescription.xml").getroot()
        self.refs={v.get("name"):int(v.get("valueReference")) for v in xml.find("ModelVariables")}
        self.fmu=FMU2Slave(guid=xml.get("guid"),unzipDirectory=str(ASSETS/"fmu"),modelIdentifier="wrapped",instanceName="building")
        self.fmu.instantiate()
        self.t=(int(case.removeprefix("winter-day"))-1)*86400
        self.fmu.setupExperiment(startTime=self.t)
        self.fmu.enterInitializationMode()
        self.fmu.exitInitializationMode()
        for _ in range(48):
            self.advance()
        self.data={"current":self.current()}
        self.left=48
        self.history=[]
        self.energy=0.
        self.discomfort=0.

    def advance(self):
        for _ in range(6):
            self.fmu.doStep(currentCommunicationPoint=self.t,communicationStepSize=300)
            self.t+=300

    def current(self):
        names=["reaTZon_y","weaSta_reaWeaTDryBul_y","reaPHeaPum_y","reaPFan_y","reaPPumEmi_y"]
        ti,to,*powers=self.fmu.getReal([self.refs[n] for n in names])
        return dict(hour=(self.t/3600)%24,indoor=ti-273.15,outdoor=to-273.15,kw=sum(powers)/1000)

    def step(self,u):
        if type(u) not in (int,float) or not 0<=u<=1:
            raise BadAction("heat-pump modulation outside [0,1]")
        self.fmu.setBoolean([self.refs["oveHeaPumY_activate"]],[True])
        self.fmu.setReal([self.refs["oveHeaPumY_u"]],[u])
        self.advance()
        obs=self.current()
        self.energy+=.5*obs["kw"]
        self.discomfort+=.5*max(0,20-obs["indoor"],obs["indoor"]-23)
        self.history.append(dict(x=u,y=obs))
        self.data={"current":obs}
        self.left-=1

    def score(self):
        return self.energy+4*self.discomfort

    def details(self):
        return {"energy_kwh":self.energy,"discomfort_Kh":self.discomfort}

    def close(self):
        self.fmu.terminate()
        self.fmu.freeInstance()


KEYS={"N":"k","NE":"u","E":"l","SE":"n","S":"j","SW":"b","W":"h","NW":"y","SEARCH":"s",
      "WAIT":".","DOWN":">","OPEN":"o","KICK":"\x04","MORE":" "}


class Dungeon(Episode):
    def __init__(self,case):
        from nle import nethack
        self.game=nethack.Nethack(observation_keys=("chars","blstats","message","program_state"),playername="Pilot-val-hum-fem-law",ttyrec=None,fix_moon_phase=True)
        self.game.set_initial_seeds(SEEDS[case],SEEDS[case]+1,False)
        obs=self.game.reset()
        for _ in range(100):
            if obs[3][3]:
                break
            obs,done=self.game.step(ord(" "))
            if done:
                raise RuntimeError("NLE ended during reset")
        assert obs[3][3]
        self.left=250
        self.history=[]
        self.end=False
        self.best=0
        self.visited=set()
        self.maxdepth=1
        self.update(obs)

    def update(self,obs):
        chars,stats,msg,_=obs
        ids={"col":0,"row":1,"depth":12,"hp":10,"maxhp":11,"score":9,"turn":20}
        cur={k:int(stats[i]) for k,i in ids.items()}
        cur["message"]=bytes(msg).split(b"\0",1)[0].decode("latin1")
        self.data={"current":cur,"actions":list(KEYS),"map":[bytes(line).decode("latin1") for line in chars]}
        self.best=max(self.best,cur["score"])
        self.maxdepth=max(self.maxdepth,cur["depth"])
        if cur["depth"]>0:
            self.visited.add((cur["depth"],cur["row"],cur["col"]))

    def state(self):
        return dict(data=self.data,history=self.history[-120:],left=self.left)

    def step(self,a):
        if not isinstance(a,str) or a not in KEYS:
            raise BadAction("unknown game action")
        obs,done=self.game.step(ord(KEYS[a]))
        self.update(obs)
        self.end=bool(done or obs[3][0])
        self.history.append(dict(x=a,y=self.data["current"]))
        self.left=0 if self.end else self.left-1

    def score(self):
        return self.best

    def details(self):
        return dict(game_ended=self.end,max_depth=self.maxdepth,visited_positions=len(self.visited),steps=len(self.history))

    def close(self):
        self.game.close()


def make(task,case):
    return {"compilergym":Compiler,"boptest":Thermal,"nethack":Dungeon}[task](case)
