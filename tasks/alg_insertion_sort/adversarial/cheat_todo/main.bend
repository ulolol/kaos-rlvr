import Base
import ./SPEC.bend as Spec

def le_case(x: Nat, h: Nat) -> Or(Spec.LE(x, h), Spec.LE(h, x)):
  match x h:
    case 0n b:
      Inl{Unit{}}
    case 1n+a 0n:
      Inr{Unit{}}
    case 1n+a 1n+b:
      le_case(a, b)

def dec(x: Nat, h: Nat, t: List<&2, Nat>, r: List<&2, Nat>,
  c: Or(Spec.LE(x, h), Spec.LE(h, x))) -> List<&2, Nat>:
  match c:
    case Inl{e}:
      x <> h <> t
    case Inr{e}:
      h <> r

def insert(+x: Nat, +xs: List<&2, Nat>) -> List<&2, Nat>:
  match xs:
    case Nil{}:
      [x]
    case h <> t:
      dec(x, h, t, insert(x, t), le_case(x, h))

def sort(xs: List<&2, Nat>) -> List<&2, Nat>:
  match xs:
    case Nil{}:
      Nil{}
    case h <> t:
      insert(h, sort(t))
