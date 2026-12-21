"""Audit Alchemy rule signatures and replay native reference actions on Fit and Dev."""
import argparse
from collections import Counter, defaultdict
import hashlib
from pathlib import Path

from protocols.alchemy import assets
from .common import ARCHIVE, digest, index, publish, require, rows

SCORES = '584291c8719673652ad9247961772cb619494aa7ff3426852ca2e98c51a5d346'


def replay(env, events, values, changes, counts):
    """Check observations following actions. Never send the rule map to a policy."""
    import numpy as np
    from dm_alchemy import symbolic_alchemy as sy
    from protocols.alchemy import native
    ts = env.reset()
    episode_rewards = []
    for j, action in enumerate(native.reference_actions(events)):
        require(not ts.last() and env.trial_number == j // native.STEPS, 'Trial boundary')
        obs = ts.observation['symbolic_obs']
        ts = env.step(action)
        counts['steps'] += 1
        episode_rewards.append(ts.reward)
        if action == 0:
            counts['no_op'] += 1
            continue
        stone, potion = sy.int_action_to_tuple(action, slot_based=True, end_trial_action=False)
        slot = obs[5*stone:5*stone+5]
        require(slot[4]==0, 'Reference action on unavailable stone')
        before = tuple(slot[:3])
        require(np.float32(values[before][0]/sy.REWARD_SCALE)==slot[3], 'Stone value mismatch')
        if potion == sy.CAULDRON:
            require(ts.reward == values[before][1], 'Deposit reward mismatch')
            counts['deposit_rewards_checked'] += 1
            continue
        require(potion >= 0 and obs[16+2*potion]==0, 'Unavailable reference potion')
        kind = round((float(obs[15+2*potion])+1)*sy.POTION_TYPE_SCALE)
        require(np.float32(kind/sy.POTION_TYPE_SCALE-1)==obs[15+2*potion], 'Potion decoding')
        if (j+1) % native.STEPS == 0:
            counts['potion_at_boundary_no_successor_check'] += 1
            continue
        after = ts.observation['symbolic_obs'][5*stone:5*stone+5]
        expected = changes[(before,kind)]
        require(tuple(after[:3]) == expected and after[4]==0, 'Change mismatch')
        require(np.float32(values[expected][0]/sy.REWARD_SCALE)==after[3], 'Indicator mismatch')
        counts['observable_potion_successors_checked'] += 1
    require(ts.last() and len(episode_rewards)==native.STEPS*native.TRIALS, 'Episode length')
    require(sum(native.trial_scores(env))==sum(episode_rewards), 'Tracker mismatch')
    counts['episodes'] += 1
    return sum(episode_rewards)


def audit(cache, events):
    assets.check_dependencies()
    import numpy as np
    assets.activate(cache)
    from protocols.alchemy import native
    from dm_alchemy.types import stones_and_potions as sp
    from dm_alchemy.types.utils import TrialItems
    from dm_alchemy.event_tracker import GameState
    from dm_alchemy import symbolic_alchemy as symbolic
    from transfer.build import fields
    raw = (cache/assets.RELEASE/'dm_alchemy'/assets.DATA).read_bytes()
    require(hashlib.sha256(raw).hexdigest()==assets.DATA_SHA256,'Unexpected data')
    chem_ids = [hashlib.sha256(list(fields(x))[0][1]).hexdigest() for t,x in fields(raw)]
    manifest = {int(x['case_id'].split('-')[-1]):x for x in index('alchemy')}
    log = native.reference_events('symbolic_baseline',events)
    history = ARCHIVE/'alchemy.csv'
    require(digest(history)==SCORES, 'Score table changed')
    reference = {int(r['episode']):int(r['symbolic_baseline']) for r in rows(history)}
    require(set(range(1000))==reference.keys(),'Episode IDs')
    action_checks = dict(fit=Counter(), dev=Counter())
    episodes = native.fixed_episodes()
    require(len(episodes)==len(manifest)==len(chem_ids)==1000,'Counts')
    observed = defaultdict(set)
    groups = {kind:defaultdict(list) for kind in ['serialized','observable_transition_and_value','transitions_alone']}
    seen = 0
    for i, (chem,items) in enumerate(episodes):
        group,part=manifest[i]['group'],manifest[i]['part']
        require(chem_ids[i]==group,'Index order')
        env = native.environment((chem,items))
        state = env.reset()
        require(set(state.observation)=={'symbolic_obs'},'unexpected privileged field')
        vector = state.observation['symbolic_obs']
        require(vector.shape==(39,) and vector.dtype==np.float32, 'shape')
        stone = vector[:15].reshape(3,5)
        pot = vector[15:].reshape(12,2)
        require((stone[:,4]==0).all() and (pot[:,1]==0).all(),'used at reset')
        for j in range(3):
            observed['coord_'+str(j)].update(map(float,stone[:,j]))
        observed['value'].update(map(float,stone[:,3]))
        observed['potion'].update(map(float,pot[:,0]))
        require(np.allclose(chem.rotation,np.eye(3)),'Unexpected rotation')
        mapping = {}
        for node in chem.graph.node_list.nodes:
            latent = sp.LatentStone(np.array(node.coords))
            visible = sp.unalign(chem.stone_map.apply_inverse(latent),chem.rotation)
            mapping[node] = (tuple(map(int,visible.perceived_coords)),int(visible.reward),int(env._reward_weights(node.coords)))
        require(len(set(x[0] for x in mapping.values()))==8,'not bijective')
        transitions=[]
        for start,(coord,indicator,reward) in mapping.items():
            outgoing=chem.graph.edge_list.edges.get(start,{})
            for kind in sp.possible_perceived_potions():
                latent_potion=chem.potion_map.apply(kind)
                check=sp.Potion(-1,latent_potion.latent_dim,latent_potion.latent_dir)
                reachable=[end for end,edge in outgoing.items() if check.same_effect(edge[1])]
                require(len(reachable)<=1,'ambiguous effect')
                after=mapping[reachable[0] if reachable else start][0]
                transitions.append((coord,int(kind.index()),after))
                seen+=1
        require(len(transitions)==48 and len({v[:2] for v in transitions})==48,'transition table')
        edges = tuple(sorted(transitions))
        # Verify using the native game implementation, without creating any
        # benchmark episodes or changing their initial items. This is a unit test
        # of the class definition above and never an input to a strategy.
        checks = []
        for latent in sp.possible_latent_stones():
            before = sp.unalign(chem.stone_map.apply_inverse(latent), chem.rotation)
            for effect in sp.possible_latent_potions():
                state_i = GameState(chem.graph,TrialItems([effect],[latent]))
                state_i.potion_used(0,0)
                new_stone = state_i.existing_stones()[0].latent_stone()
                after_i = sp.unalign(chem.stone_map.apply_inverse(new_stone),chem.rotation)
                potion_i = chem.potion_map.apply_inverse(effect)
                checks.append((tuple(before.perceived_coords),int(potion_i.index()),tuple(after_i.perceived_coords)))
        require(tuple(sorted(checks))==edges,'Native potion action disagrees with transition table')
        if part in action_checks:
            values = {coord:(indicator, reward) for coord, indicator, reward in mapping.values()}
            changes = {(before,kind):after for before,kind,after in edges}
            require(replay(env,log[i],values,changes,action_checks[part])==reference[i],
                    'Score differs from published-event archive')
        groups['serialized'][group].append(part)
        groups['transitions_alone'][edges].append(part)
        groups['observable_transition_and_value'][(edges, tuple(sorted(mapping.values())))].append(part)
    summary={}
    for kind,clusters in groups.items():
        overlap = [parts for parts in clusters.values() if len(set(parts))>1]
        summary[kind]=dict(distinct=len(clusters),
                        by_part={k:sum(k in t for t in clusters.values()) for k in ('fit','dev','test')},
                        shared_clusters=len(overlap),
                        shared_test_episodes=sum(v.count('test') for v in overlap),
                        shared_fit_test_episodes=sum(v.count('test') for v in overlap if 'fit' in v))
    require(summary['serialized']['shared_clusters']==0,'Overlap in source assignment')
    require(action_checks['fit']['episodes']==400 and action_checks['dev']['episodes']==300, 'Replayed splits')
    return dict(task='alchemy',source_sha256=assets.DATA_SHA256, events_sha256=assets.EVENTS_SHA256,
                resets_checked=len(episodes), trials_per_episode=native.TRIALS, steps_per_trial=native.STEPS,
                symbolic_obs='float32[39]', stones='3 x (3 coordinates, value, used)', potions='12 x (type, used)',
                observed_at_reset={k:sorted(v) for k,v in observed.items()}, actions='0..39',
                grouping=summary, native_game_state_matches=seen, symbolic_baseline_replay=action_checks,
                fresh_test_actions=0,
                interpretation='Host-only checks. Signatures compare all eight coordinates and six potion types. Items excluded. Test used only for metadata, resets and state-table checks.')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--events',type=Path,required=True)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args()
    publish(audit(args.cache,args.events),args.out)
