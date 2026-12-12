"""Wire fixture equivalent to DeepMind's NoOpBot on the default integer spec."""
import json
import sys

for line in sys.stdin.buffer:
    timestep = json.loads(line)
    if timestep["step_type"] == 2:
        break
    print(0, flush=True)
