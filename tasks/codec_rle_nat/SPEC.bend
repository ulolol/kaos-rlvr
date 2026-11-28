# Human-owned specification for Run-Length Encoding Codec

import Base

type Run is Data:
  Run{val: Nat, extra: Nat}

def expand(+v: Nat, k: Nat, tl: List<&2, Nat>) -> List<&2, Nat>:
  match k:
    case 0n:
      v <> tl
    case 1n+p:
      v <> expand(v, p, tl)

def list_eq_fin(b: Bool, rec: Bool) -> Bool:
  match b:
    case True{}:
      rec
    case False{}:
      False{}

def list_eq(xs: List<&2, Nat>, ys: List<&2, Nat>) -> Bool:
  match xs ys:
    case Nil{} Nil{}:
      True{}
    case Nil{} yh <> yt:
      False{}
    case xh <> xt Nil{}:
      False{}
    case xh <> xt yh <> yt:
      list_eq_fin(Cmp.is_eq(Nat.cmp(xh, yh)), list_eq(xt, yt))
