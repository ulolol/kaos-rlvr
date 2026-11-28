# Human-owned specification for Natural Number Arithmetic

import Base

def spec_add(a: Nat, b: Nat) -> Nat:
  match a:
    case 0n:
      b
    case 1n+p:
      1n+spec_add(p, b)
