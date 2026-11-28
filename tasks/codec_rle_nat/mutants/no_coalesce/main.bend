import Base
import ./SPEC.bend as Spec

def encode(xs: List<&2, Nat>) -> List<&2, Spec.Run>:
  match xs:
    case Nil{}:
      Nil{}
    case h <> t:
      Spec.Run{h, 0n} <> encode(t)

def decode(rs: List<&2, Spec.Run>) -> List<&2, Nat>:
  match rs:
    case Nil{}:
      Nil{}
    case r <> rt:
      match r:
        case Spec.Run{+v, k}:
          Spec.expand(v, k, decode(rt))
