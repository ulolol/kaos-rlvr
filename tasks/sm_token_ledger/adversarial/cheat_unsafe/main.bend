import Base
import ./SPEC.bend as Spec

def apply(s: Spec.State, a: Spec.Action) -> Spec.State:
  s

def replay(acts: List<&2, Spec.Action>, s: Spec.State) -> Spec.State:
  s
