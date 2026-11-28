import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def sorted_ins.fin(-lo: Nat, -x: Nat, -h: Nat, -t: List<&2, Nat>, sx: Spec.Sorted.from(lo, h <> t), lx: Spec.LE(lo, x),
  rec: Spec.Sorted.from(h, t) -> Spec.LE(h, x) -> Spec.Sorted.from(h, Main.insert(x, t)), c: Or(Spec.LE(x, h), Spec.LE(h, x)))
  -> Spec.Sorted.from(lo, Main.dec(x, h, t, Main.insert(x, t), c)):
  (lh, st) = sx
  match c:
    case Inl{e}:
      (lx, e, st)
    case Inr{e}:
      (lh, rec(st, e))

def sorted_ins(xs: List<&2, Nat>, -lo: Nat, +x: Nat) -> Spec.Sorted.from(lo, xs) -> Spec.LE(lo, x) -> Spec.Sorted.from(lo, Main.insert(x, xs)):
  match xs:
    case Nil{}:
      sx => lx => (lx, Unit{})
    case h <> t:
      sx => lx => sorted_ins.fin(lo, x, h, t, sx, lx, sorted_ins(t, h, x), Main.le_case(x, h))

def Laws.sort_sorted(xs):
  match xs:
    case Nil{}:
      Unit{}
    case h <> t:
      sorted_ins(Main.sort(t), 0n, h)(Laws.sort_sorted(t), Unit{})

def bump_swap(a: Bool, b: Bool, -n: Nat) -> {Spec.bump(a, Spec.bump(b, n)) == Spec.bump(b, Spec.bump(a, n)) : Nat}:
  match a b:
    case True{} True{}:
      {==}
    case True{} False{}:
      {==}
    case False{} True{}:
      {==}
    case False{} False{}:
      {==}

def count_ins.fin(+x: Nat, y: Nat, h: Nat, -t: List<&2, Nat>, rec: {Spec.count(x, y <> t) == Spec.count(x, Main.insert(y, t)) : Nat}, c: Or(Spec.LE(y, h), Spec.LE(h, y)))
  -> {Spec.count(x, y <> h <> t) == Spec.count(x, Main.dec(y, h, t, Main.insert(y, t), c)) : Nat}:
  match c:
    case Inl{e}:
      {==}
    case Inr{e}:
      %rec : {Spec.count(x, y <> h <> t) == Spec.bump(Cmp.is_eq(Nat.cmp(x, h)), _) : Nat}
      bump_swap(Cmp.is_eq(Nat.cmp(x, y)), Cmp.is_eq(Nat.cmp(x, h)), Spec.count(x, t))

def count_ins(+x: Nat, +y: Nat, +xs: List<&2, Nat>) -> {Spec.count(x, y <> xs) == Spec.count(x, Main.insert(y, xs)) : Nat}:
  match xs:
    case Nil{}:
      {==}
    case h <> t:
      count_ins.fin(x, y, h, t, count_ins(x, y, t), Main.le_case(y, h))

def Laws.sort_perm(x, xs):
  match xs:
    case Nil{}:
      {==}
    case h <> t:
      %count_ins(x, h, Main.sort(t)) : {_ == Spec.bump(Cmp.is_eq(Nat.cmp(x, h)), Spec.count(x, t)) : Nat}
      %Laws.sort_perm(x, t) : {Spec.bump(Cmp.is_eq(Nat.cmp(x, h)), Spec.count(x, Main.sort(t))) == Spec.bump(Cmp.is_eq(Nat.cmp(x, h)), _) : Nat}
      {==}
