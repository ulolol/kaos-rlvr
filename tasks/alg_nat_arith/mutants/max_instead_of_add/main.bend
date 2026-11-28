import Base
import ./SPEC.bend as Spec

def add(a: Nat, b: Nat) -> Nat:
  match a b:
    case 0n b0:
      b0
    case 1n+a1 0n:
      1n+a1
    case 1n+a1 1n+b1:
      1n+add(a1, b1)

def mul(a: Nat, +b: Nat) -> Nat:
  match a b:
    case 0n b0:
      0n
    case 1n+a1 0n:
      0n
    case 1n+a1 1n+b1:
      1n+a1
