"""Host-only review of paired conditions. No provider, sandbox or solver execution."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
import re
from types import MappingProxyType

from .checks.common import INDEX, digest, index, require

TASKS = ('macro','bbob','alchemy','hpob','pbo','boptest','nab','aslib','movielens','m4')
CLIENTS = ('claude','codex','dsh')
REPEATS = (1,2,3)
FOLDS = MappingProxyType({'aslib':10,'movielens':5})
ROLES = MappingProxyType({'H':frozenset({'law','procedure'}), 'P':frozenset({'procedure'}),
                          'R':frozenset({'law'}), 'A':frozenset()})


def sha(data):
    return sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(',',':')).encode('utf8')


def label(x):
    # Host-allocated opaque names. Never inherit a filename supplied by a policy.
    return type(x) is str and bool(re.fullmatch(r'entry_[0-9]+',x))


def text(x):
    return type(x) is str and bool(x.strip())


def payload(x):
    require(type(x) is bytes and bool(x),'Expected nonempty bytes from host')
    return sha(x)


@dataclass(frozen=True)
class Scope:
    task: str
    outer: int | None
    client: str
    model: str
    repeat: int
    lineage: str

    def __post_init__(self):
        require(self.task in TASKS and self.client in CLIENTS,'Unknown task/client')
        require(type(self.repeat) is int and self.repeat in REPEATS,'Invalid repeat')
        require(text(self.model) and text(self.lineage),'Explicit model and training lineage required')
        if self.task in FOLDS:
            require(type(self.outer) is int and 1<=self.outer<=FOLDS[self.task],
                    'Explicit official outer fold required')
        else:
            require(self.outer is None,'No outer fold on this task')

    def identity(self):
        # Never infer an outer from an index filename or from the result of a run.
        next(index(self.task))
        return sha(encode(dict(scope=asdict(self), index=digest(INDEX/(self.task+'.csv')))))


@dataclass(frozen=True)
class Record:
    phase: str
    event_hash: str


class TrainingLog:
    """In-memory rehearsal of a serial request/receipt pair.

    The scorer, access policy and evidence records are trusted host inputs.
    This is not a security boundary or an authorization for any Dev submission.
    """
    def __init__(self, scope, prior, *, reviewed_fields, nullable=frozenset()):
        require(type(scope) is Scope,'Explicit training scope required')
        require(type(reviewed_fields) is frozenset and
                all(type(k) is str and re.fullmatch('[A-Za-z][A-Za-z0-9_]*',k) for k in reviewed_fields),
                'Pre-approved Dev fields required')
        require(type(nullable) is frozenset and nullable<=reviewed_fields and
                (not nullable or (scope.task=='boptest' and nullable<={'pele_tot','pgas_tot','pdih_tot'})),
                'Only explicitly unavailable supply KPIs may be null')
        self._fields = reviewed_fields
        self._nullable = nullable
        self._task = scope.task
        self._scope = scope.identity()
        self._versions = {}
        self._frozen = None
        self._records = ()
        self._pending = None
        self._closed = False
        self._record('prior', [payload(prior), sorted(reviewed_fields), sorted(nullable)])

    @property
    def records(self):
        return self._records

    def _record(self, phase, data):
        require(not self._closed,'Training frozen')
        parent = self._records[-1].event_hash if self._records else self._scope
        entry = Record(phase,sha(encode([self._scope,parent,phase,data])))
        self._records += (entry,)
        return entry.event_hash

    def fit(self, *, stage, evidence):
        require(stage=='fit' and self._pending is None,'Unexpected Fit input or pending validation')
        return self._record('fit',payload(evidence))

    def register(self, *, candidate, entries):
        """Commit the exact candidate and eligible export byte strings before feedback."""
        require(self._pending is None and type(entries) is dict and all(label(k) for k in entries),
                'Use an explicit host-allocated inventory outside pending requests')
        items = {k:payload(v) for k,v in entries.items()}
        event = self._record('version', [payload(candidate),items])
        self._versions[event] = items
        return event

    def request_dev(self, *, version, prediction):
        require(self._pending is None and version in self._versions,'Pending request or unknown candidate')
        require(any(e.phase=='fit' for e in self._records),'Record Fit evidence before this validation path')
        self._pending = self._record('request', [version,payload(prediction)])
        return self._pending

    def receive(self, *, request_id, stage, native):
        """Only explicit, exact Dev field sets. No implicit per-case or aggregate access."""
        require(self._pending is not None and request_id==self._pending and stage=='dev',
                'Wrong stage or stale receipt')
        require(type(native) is dict and set(native)==self._fields,'Extra/missing Dev fields')
        for k,v in native.items():
            if self._task=='bbob' and k=='ERT' and v=='inf':
                continue
            if v is None and k in self._nullable:
                continue
            require(type(v) in (float,int) and math.isfinite(v),'Expected finite numeric feedback')
        # A zero-field example acknowledges completion without releasing any scores.
        receipt = self._record('feedback', [request_id,native])
        self._pending = None
        return receipt, dict(native)

    def failure(self, *, request_id, technical_record):
        require(self._pending is not None and request_id==self._pending,'Wrong failed request')
        event = self._record('failure',[request_id,payload(technical_record)])
        self._pending = None
        return event

    def revision(self, decision):
        require(self._pending is None and self._records[-1].phase in ('fit','feedback','failure'),
                'Missing new observation or decision already logged')
        return self._record('revision',payload(decision))

    def freeze(self, *, version, selection_record, materials):
        """Record a pre-selected version. Never pick the last or highest score implicitly."""
        require(not self._closed and self._pending is None,'Cannot freeze now')
        require(version in self._versions,'Selected candidate not in this history')
        pos = next(i for i,e in enumerate(self._records) if e.event_hash==version)
        support = tuple(e for e in self._records[:pos+1] if e.phase in ('prior','fit','feedback'))
        lineage = self._records[-1].event_hash
        snap = Snapshot(self._scope, lineage, version, payload(selection_record), support, tuple(materials))
        inventory = snap.validate()
        require({k:m.digest for k,m in inventory.items()}==self._versions[version],
                'Export inventory differs from the selected version')
        self._frozen = snap.fingerprint()
        self._closed = True
        return snap

    def authenticates(self, snap):
        return (self._closed and type(snap) is Snapshot and snap.scope==self._scope
                and snap.fingerprint()==self._frozen)


@dataclass(frozen=True)
class Material:
    """Host attestation. Content can be code or text. No filesystem paths or auto-classifier."""
    key: str
    role: str
    needs: tuple
    evidence: tuple
    scope: str
    version: str
    digest: str
    reviewer_record: str
    release_checked: bool
    content: bytes


@dataclass(frozen=True)
class Snapshot:
    scope: str
    lineage: str
    version: str
    selection_record: str
    support: tuple
    materials: tuple

    def validate(self):
        require(type(self.support) is tuple and type(self.materials) is tuple
                and all(type(v) is Record and v.phase in ('prior','fit','feedback') for v in self.support),
                'Unknown evidence phase')
        known = {v.event_hash for v in self.support}
        require(len(known)==len(self.support) and self.support and self.support[0].phase=='prior',
                'Missing prior or duplicate evidence')
        keys = {}
        bodies = set()
        for m in self.materials:
            require(type(m) is Material and m.scope==self.scope and m.version==self.version,
                    'Material from a different split, version or run')
            require(label(m.key) and m.key not in keys,'Invalid or duplicate entry name')
            require(m.role in ('law','procedure'),'Mixed or unclassified material')
            require(type(m.needs) is tuple and all(label(k) for k in m.needs)
                    and len(set(m.needs))==len(m.needs),'Invalid dependency list')
            require(type(m.evidence) is tuple and bool(m.evidence) and set(m.evidence)<=known,
                    'Missing, later or unrelated evidence')
            require(m.release_checked is True and text(m.reviewer_record),'Missing host review')
            require(m.digest==payload(m.content) and m.digest not in bodies,'Changed or aliased bytes')
            bodies.add(m.digest)
            keys[m.key]=m
        done, visiting = set(), set()
        def walk(k):
            require(k in keys,'Unknown dependency')
            if k in done:
                return
            require(k not in visiting,'Dependency cycle')
            visiting.add(k)
            for dep in keys[k].needs:
                walk(dep)
            visiting.remove(k)
            done.add(k)
        for k in keys:
            walk(k)
        return keys

    def fingerprint(self):
        self.validate()
        facts = asdict(self)
        for entry in facts['materials']:
            del entry['content']
        return sha(encode(facts))


def packet(*, scope, common, view, snapshot=None, host=None):
    """Only the common host-approved bytes and reviewed entry contents cross the boundary.

    A fresh workspace and safe execution must still be provided by an external host.
    The caller cannot append a free-form condition-dependent hint to this function.
    """
    require(type(scope) is Scope and type(view) is str and view in ROLES,'Unknown scope or view')
    payload(common)
    if view=='A':
        require(snapshot is None and host is None,'Independent condition must not receive training data')
        return common, ()
    require(type(host) is TrainingLog and host.authenticates(snapshot),'Unregistered snapshot')
    require(scope.identity()==snapshot.scope,'Unrelated snapshot')
    materials = snapshot.validate()
    chosen = {k for k,v in materials.items() if v.role in ROLES[view]}
    for key in chosen:
        require(set(materials[key].needs)<=chosen,'Projection would break a dependency')
    return common, tuple((k,materials[k].content) for k in sorted(chosen))


def compare(*, scope, common, left, right, snapshot, host):
    """Project both inputs from a single reviewed snapshot. No scores or treatment assignment."""
    require(left!=right,'Choose two distinct views')
    def make(v):
        return packet(scope=scope, common=common, view=v, snapshot=None if v=='A' else snapshot,
                      host=None if v=='A' else host)
    a,b = make(left),make(right)
    prior = snapshot.support[0].event_hash
    prior_laws = sum(m.role=='law' and set(m.evidence)=={prior} for m in snapshot.materials)
    return dict(snapshot=snapshot.fingerprint(), common=sha(common), views=[left,right],
                prior_only_laws=prior_laws, discovery_verified=False, usage_verified=False,
                identical_access=a==b, entry_counts=[len(a[1]),len(b[1])],
                status='no_material_difference' if a==b else 'different_material_available')



class Readiness:
    """Host-only readiness receipt for the shared-snapshot path, never an executor.

    This checks a declared comparison as a whole. All views share one approved
    task/permission/budget description. It cannot prove the OS enforced it.
    """
    def __init__(self, *, scope, common, access, budget, views, snapshot, host):
        require(type(views) is tuple and len(views)>1 and len(set(views))==len(views),
                'Explicit comparison views required')
        self._packets={}
        for v in views:
            msg,items=packet(scope=scope,common=common,view=v,
                             snapshot=None if v=='A' else snapshot,
                             host=None if v=='A' else host)
            self._packets[v]=sha(encode([sha(msg),[(k,sha(value)) for k,value in items]]))
        self._context=sha(encode([scope.identity(),snapshot.fingerprint(),payload(access),
                                  payload(budget),self._packets]))
        self._task=scope.task
        self._reviewed={}

    def record(self, view, *, policy, nab_data=None, dev_predictions=None):
        require(view in self._packets and view not in self._reviewed,'Unknown or duplicate condition')
        calibration=None
        if self._task=='nab':
            from .checks.nab import calibration as calculate
            require(nab_data is not None and dev_predictions is not None,'Dev predictions required')
            thresholds=calculate(nab_data,dev_predictions)
            require(set(thresholds)=={'standard','reward_low_FN_rate','reward_low_FP_rate'},
                    'All Dev profiles required')
            for v in thresholds.values():
                require(type(v) in (float,int) and math.isfinite(v),'Missing Dev threshold')
            calibration=[sha(encode(dev_predictions)),thresholds]
        else:
            require(nab_data is None and dev_predictions is None,'Unexpected calibration')
        self._reviewed[view]=sha(encode([self._context,view,payload(policy),calibration]))

    def receipt(self):
        require(self._reviewed.keys()==self._packets.keys(),'A comparison condition is still missing')
        return dict(mode='review_only', launch_enabled=False,
                    receipt=sha(encode([self._context,self._reviewed])),
                    distinct_inputs=len(set(self._packets.values())), conditions=len(self._packets))
