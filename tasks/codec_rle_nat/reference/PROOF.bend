import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def Laws.encode_empty():
  {==}

def push_decode.fin(+v: Nat, +w: Nat, k: Nat, rt: List<&2, Spec.Run>, c: Or({v == w : Nat}, Unit))
  -> {v <> Spec.expand(w, k, Main.decode(rt)) == Main.decode(Main.push.fin(v, w, k, rt, c)) : List<&2, Nat>}:
  match c:
    case Inl{e}:
      %Equal.sym(Nat, v, w, e) : {_ <> Spec.expand(w, k, Main.decode(rt)) == w <> Spec.expand(w, k, Main.decode(rt)) : List<&2, Nat>}
      {==}
    case Inr{u}:
      {==}

def push_decode(+v: Nat, rs: List<&2, Spec.Run>)
  -> {v <> Main.decode(rs) == Main.decode(Main.push(v, rs)) : List<&2, Nat>}:
  match rs:
    case Nil{}:
      {==}
    case r <> rt:
      match r:
        case Spec.Run{+w, k}:
          push_decode.fin(v, w, k, rt, Main.nat_eq(v, w))

def Laws.roundtrip(xs):
  match xs:
    case Nil{}:
      {==}
    case h <> t:
      %push_decode(h, Main.encode(t)) : {_ == h <> t : List<&2, Nat>}
      %Equal.sym(List<&2, Nat>, Main.decode(Main.encode(t)), t, Laws.roundtrip(t)) : {h <> _ == h <> t : List<&2, Nat>}
      {==}

def nat_eq_refl(x: Nat) -> {Main.nat_eq(x, x) == Inl{{==}} : Or({x == x : Nat}, Unit)}:
  match x:
    case 0n:
      {==}
    case 1n+p:
      %Equal.sym(Or({p == p : Nat}, Unit), Main.nat_eq(p, p), Inl{{==}}, nat_eq_refl(p)) : {Main.nat_eq_step(p, p, _) == Inl{{==}} : Or({1n+p == 1n+p : Nat}, Unit)}
      {==}

def Laws.encode_coalesces_pair(x):
  %Equal.sym(Or({x == x : Nat}, Unit), Main.nat_eq(x, x), Inl{{==}}, nat_eq_refl(x)) : {Main.push.fin(x, x, 0n, Nil{}, _) == [Spec.Run{x, 1n}] : List<&2, Spec.Run>}
  {==}
