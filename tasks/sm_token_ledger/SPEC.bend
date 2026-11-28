# Human-owned specification for Agent Token-Budget Ledger

import Base

type State is Data:
  State{balance: Nat, spent: Nat}

type Action is Data:
  Spend{amt: Nat}
  Refund{amt: Nat}

def total(s: State) -> Nat:
  match s:
    case State{bal, sp}:
      Nat.add(bal, sp)

def sub_opt(a: Nat, b: Nat) -> Maybe<&2, Nat>:
  match a b:
    case a0 0n:
      Some{a0}
    case 0n 1n+b1:
      None{}
    case 1n+a1 1n+b1:
      sub_opt(a1, b1)
