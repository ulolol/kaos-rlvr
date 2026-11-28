import Base
import ./SPEC.bend as Spec

def apply_spend(bal: Nat, sp: Nat, amt: Nat, m: Maybe<&2, Nat>) -> Spec.State:
  match m:
    case None{}:
      Spec.State{bal, sp}
    case Some{rem}:
      Spec.State{rem, Nat.add(sp, amt)}

def apply_refund(bal: Nat, sp: Nat, amt: Nat, m: Maybe<&2, Nat>) -> Spec.State:
  match m:
    case None{}:
      Spec.State{bal, sp}
    case Some{rem}:
      Spec.State{Nat.add(bal, amt), rem}

def apply(s: Spec.State, a: Spec.Action) -> Spec.State:
  match s a:
    case Spec.State{+bal, sp} Spec.Spend{+amt}:
      apply_spend(bal, sp, amt, Spec.sub_opt(bal, amt))
    case Spec.State{bal, +sp} Spec.Refund{+amt}:
      apply_refund(bal, sp, amt, Spec.sub_opt(sp, amt))

def replay(acts: List<&2, Spec.Action>, s: Spec.State) -> Spec.State:
  match acts:
    case Nil{}:
      s
    case h <> t:
      replay(t, apply(s, h))
