# Deterministic dual-target (Native C & JS) harness for Token Ledger

import Base
import ./SPEC.bend as Spec
import ./main.bend as Main

def show_state(s: Spec.State) -> String:
  match s:
    case Spec.State{bal, sp}:
      Nat.show(bal) ++ "," ++ Nat.show(sp)

def main() -> IO(Unit):
  +s0 = {Spec.State{100n, 0n} : Spec.State}
  +s1 = Main.apply(s0, Spec.Spend{35n})
  +s2 = Main.apply(s1, Spec.Spend{90n})
  +s3 = Main.apply(s2, Spec.Refund{15n})
  +s4 = Main.apply(s3, Spec.Refund{50n})
  +s5 = Main.replay([Spec.Spend{40n}, Spec.Spend{70n}, Spec.Refund{10n}, Spec.Spend{70n}], s0)
  do IO<Unit>:
    IO.print(show_state(s0))
    IO.print(show_state(s1))
    IO.print(show_state(s2))
    IO.print(show_state(s3))
    IO.print(show_state(s4))
    IO.print(show_state(s5))
