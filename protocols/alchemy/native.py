"""Symbolic Alchemy using the official fixed evaluation episodes and scorer.

Only import this module after assets.activate().
"""
from __future__ import annotations

import itertools
import json

from dm_alchemy import io, symbolic_alchemy, symbolic_alchemy_bots, symbolic_alchemy_trackers
from dm_alchemy.encode import (
    chemistries_proto_conversion,
    symbolic_actions_pb2,
    symbolic_actions_proto_conversion,
)
import numpy as np

if __package__:
    from . import assets
else:
    import assets


EPISODES = 1000
TRIALS = 10
STEPS = 20
REFERENCES = ("baseline", "ideal_observer", "search_oracle",
              "belief_state_predict", "ground_truth_predict")
SUPPLEMENTAL = ("symbolic_baseline", "symbolic_bs", "symbolic_gt", "symbolic_predict_features",
                "symbolic_predict_chemistry", "symbolic_predict_chem_feat")


def require(condition, message):
    # Protocol checks must also hold with python -O.
    if not condition:
        raise ValueError(message)


def fixed_episodes():
    rows = chemistries_proto_conversion.load_chemistries_and_items(assets.DATA)
    require(len(rows) == EPISODES, "Expected 1,000 evaluation episodes")
    for chemistry, items in rows:
        require(items.num_trials == TRIALS and
                all(len(t.stones) == 3 and len(t.potions) == 12 for t in items.trials),
                "Unexpected number of trials or items")
    return rows


def reference_events(name, archive=None):
    if name in SUPPLEMENTAL:
        data = assets.supplemental_events(archive, name)
    else:
        require(name in REFERENCES, "Unknown event archive")
        require(archive is None, "For a built-in archive omit --events-archive")
        data = io.read_proto("agent_events/" + name)
    proto = symbolic_actions_pb2.EvaluationSetEvents.FromString(data)
    events = symbolic_actions_proto_conversion.proto_to_evaluation_set_events(proto)
    require(len(events) == EPISODES and all(len(e) == TRIALS for e in events),
            "Incomplete upstream event archive")
    return events


def environment(episode):
    chemistry, items = episode
    env = symbolic_alchemy.get_symbolic_alchemy_fixed(chemistry=chemistry, episode_items=items)
    require(env.max_steps_per_trial == STEPS, "Trial length changed")
    actions = env.action_spec()
    require((actions.shape, int(actions.minimum), int(actions.maximum)) == ((), 0, 39),
            "Expected the native 40 integer actions, including no-op")
    obs = env.observation_spec()
    require(set(obs) == {"symbolic_obs"} and obs["symbolic_obs"].shape == (39,)
            and obs["symbolic_obs"].dtype == np.float32, "Unexpected observation spec")
    tracker = symbolic_alchemy_trackers.ScoreTracker(env._reward_weights)
    env.add_trackers({tracker.NAME: tracker})
    return env


def trial_scores(env):
    require(env.is_last_step(), "Episode did not terminate")
    score = env.episode_returns()["score"]
    # ScoreTracker logs a trial-start entry as well as each action.
    actions = score["per_action"]
    totals = [int(v) for v in score["per_trial"]]
    require(len(actions) == TRIALS * (STEPS + 1) and len(totals) == TRIALS,
            "Unexpected number of tracker entries")
    for i, total in enumerate(totals):
        offset = i * (STEPS + 1) + 1
        require(total == sum(actions[offset:offset + STEPS]), "ScoreTracker mismatch")
    return totals


def replay(env, events):
    """Match the upstream tutorial, including the official ReplayBot."""
    symbolic_alchemy_bots.ReplayBot(events, env).run_episode()
    return trial_scores(env)


def reference_actions(events):
    """Independent integer replay of the same events in ReplayBot order."""
    for trial in events:
        records = trial.events_list()
        require(len(records) <= STEPS, "Too many events in one trial")
        for stone, potion, _ in records:
            yield int(symbolic_alchemy.tuple_action_to_int(
                (int(stone), int(potion)), slot_based=True, end_trial_action=False))
        yield from itertools.repeat(0, STEPS - len(records))


def encode_timestep(ts) -> bytes:
    """The agent sees dm_env.TimeStep only, with float32 observations as JSON numbers."""
    obs = ts.observation["symbolic_obs"]
    require(set(ts.observation) == {"symbolic_obs"} and obs.shape == (39,)
            and obs.dtype == np.float32, "Non-native observation")
    row = {"step_type": int(ts.step_type), "reward": ts.reward, "discount": ts.discount,
           "observation": {"symbolic_obs": obs.tolist()}}
    return json.dumps(row, allow_nan=False, separators=(",", ":")).encode("ascii") + b"\n"


def interact(env, decide, finish=None):
    """Call env.step exactly once per accepted integer. No auto-deposit or end action."""
    ts = env.reset()
    require(ts.first() and ts.reward is None and ts.discount is None, "Invalid reset")
    actions, rewards = [], []
    for i in range(TRIALS * STEPS):
        require(not ts.last() and env.trial_number == i // STEPS, "Unexpected trial boundary")
        action = decide(ts)
        require(type(action) is int and 0 <= action <= 39, "Expected integer action 0..39")
        actions.append(action)
        ts = env.step(action)
        rewards.append(ts.reward)
    require(ts.last(), "No LAST timestep after 200 actions")
    if finish is not None:
        finish(ts)
    totals = trial_scores(env)
    for i, total in enumerate(totals):
        require(total == sum(rewards[i * STEPS:(i + 1) * STEPS]), "TimeStep reward mismatch")
    return totals, actions


def replay_integers(env, actions):
    fixed = list(actions)
    require(len(fixed) == TRIALS * STEPS, "Expected 200 integer actions")
    it = iter(fixed)
    totals, _ = interact(env, lambda _: next(it))
    return totals
