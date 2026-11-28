# Human-owned laws for Insertion Sort

import Base
import ./SPEC.bend as Spec
import ./main.bend as Main

law sort_sorted:
  for +xs: List<&2, Nat>
  Spec.Sorted(Main.sort(xs))

law sort_perm:
  for +x  : Nat
  for +xs : List<&2, Nat>
  {Spec.count(x, Main.sort(xs)) == Spec.count(x, xs) : Nat}
