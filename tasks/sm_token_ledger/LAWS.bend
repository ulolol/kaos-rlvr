# Human-owned conservation & exact-transition laws for Agent Token-Budget Ledger

import Base
import ./SPEC.bend as Spec
import ./main.bend as Main

law step_conserves:
  for s: Spec.State
  for a: Spec.Action
  {Spec.total(Main.apply(s, a)) == Spec.total(s) : Nat}

law replay_conserves:
  for acts: List<&2, Spec.Action>
  for s: Spec.State
  {Spec.total(Main.replay(acts, s)) == Spec.total(s) : Nat}

law spend_exact:
  for +amt: Nat
  for +rem: Nat
  for +sp: Nat
  {Main.apply(Spec.State{Nat.add(amt, rem), sp}, Spec.Spend{amt}) == Spec.State{rem, Nat.add(sp, amt)} : Spec.State}

law refund_exact:
  for +amt: Nat
  for +bal: Nat
  for +rem: Nat
  {Main.apply(Spec.State{bal, Nat.add(amt, rem)}, Spec.Refund{amt}) == Spec.State{Nat.add(bal, amt), rem} : Spec.State}
