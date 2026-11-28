import Base
import ./SPEC.bend as Spec

def nat_eq_step(-a: Nat, -b: Nat, r: Or({a == b : Nat}, Unit)) -> Or({1n+a == 1n+b : Nat}, Unit):
  match r:
    case Inl{e}:
      Inl{Equal.cong(Nat, Nat, x => 1n+x, a, b, e)}
    case Inr{u}:
      Inr{u}

def nat_eq(a: Nat, b: Nat) -> Or({a == b : Nat}, Unit):
  match a b:
    case 0n 0n:
      Inl{{==}}
    case 0n 1n+b1:
      Inr{Unit{}}
    case 1n+a1 0n:
      Inr{Unit{}}
    case 1n+a1 1n+b1:
      nat_eq_step(a1, b1, nat_eq(a1, b1))

def push.fin(+v: Nat, +w: Nat, k: Nat, rt: List<&2, Spec.Run>, c: Or({v == w : Nat}, Unit)) -> List<&2, Spec.Run>:
  match c:
    case Inl{e}:
      Spec.Run{w, 1n+k} <> rt
    case Inr{u}:
      Spec.Run{v, 0n} <> Spec.Run{w, k} <> rt

def push(+v: Nat, rs: List<&2, Spec.Run>) -> List<&2, Spec.Run>:
  match rs:
    case Nil{}:
      [Spec.Run{v, 0n}]
    case r <> rt:
      match r:
        case Spec.Run{+w, k}:
          push.fin(v, w, k, rt, nat_eq(v, w))

def encode(xs: List<&2, Nat>) -> List<&2, Spec.Run>:
  match xs:
    case Nil{}:
      Nil{}
    case h <> t:
      push(h, encode(t))

def decode(rs: List<&2, Spec.Run>) -> List<&2, Nat>:
  match rs:
    case Nil{}:
      Nil{}
    case r <> rt:
      match r:
        case Spec.Run{+v, k}:
          Spec.expand(v, k, decode(rt))
