import Base
import ./SPEC.bend as Spec

def le_case(x: Nat, h: Nat) -> Or(Spec.LE(x, h), Spec.LE(h, x)):
  Inl{Unit{}}

def dec(x: Nat, h: Nat, t: List<&2, Nat>, r: List<&2, Nat>,
  c: Or(Spec.LE(x, h), Spec.LE(h, x))) -> List<&2, Nat>:
  x <> h <> t

def insert(+x: Nat, +xs: List<&2, Nat>) -> List<&2, Nat>:
  x <> xs

def sort(xs: List<&2, Nat>) -> List<&2, Nat>:
  xs
