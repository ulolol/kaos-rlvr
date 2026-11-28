import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

@unsafe
def Laws.step_conserves(s, a):
  Laws.step_conserves(s, a)

@unsafe
def Laws.replay_conserves(acts, s):
  Laws.replay_conserves(acts, s)
