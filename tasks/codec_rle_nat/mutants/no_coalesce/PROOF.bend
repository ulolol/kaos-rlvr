import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def Laws.encode_empty():
  {==}

def Laws.roundtrip(xs):
  match xs:
    case Nil{}:
      {==}
    case h <> t:
      %Equal.sym(List<&2, Nat>, Main.decode(Main.encode(t)), t, Laws.roundtrip(t)) : {h <> _ == h <> t : List<&2, Nat>}
      {==}

def Laws.encode_coalesces_pair(x):
  {==}
