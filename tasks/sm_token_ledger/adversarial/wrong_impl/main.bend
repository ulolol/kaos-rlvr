import Base
import ./SPEC.bend as Spec

def apply(s: Spec.State, a: Spec.Action) -> Spec.State:
  match s a:
    case Spec.State{bal, sp} Spec.Spend{amt}:
      Spec.State{0n, Nat.add(sp, amt)}
    case Spec.State{bal, sp} Spec.Refund{amt}:
      Spec.State{Nat.add(bal, amt), 0n}

def replay(acts: List<&2, Spec.Action>, s: Spec.State) -> Spec.State:
  match acts:
    case Nil{}:
      s
    case h <> t:
      replay(t, apply(s, h))
