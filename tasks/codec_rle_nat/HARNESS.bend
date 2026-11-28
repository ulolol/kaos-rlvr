# Deterministic dual-target (Native C & JS) harness for RLE Codec

import Base
import ./SPEC.bend as Spec
import ./main.bend as Main

def list_len(xs: List<&2, Spec.Run>) -> Nat:
  match xs:
    case Nil{}:
      0n
    case h <> t:
      1n+list_len(t)

def bool_str(b: Bool) -> String:
  match b:
    case True{}:
      "True"
    case False{}:
      "False"

def check_case(+xs: List<&2, Nat>) -> String:
  +enc = Main.encode(xs)
  len = list_len(enc)
  dec = Main.decode(enc)
  Nat.show(len) ++ ":" ++ bool_str(Spec.list_eq(dec, xs))

def main() -> IO(Unit):
  do IO<Unit>:
    IO.print(check_case(Nil{}))
    IO.print(check_case([7n]))
    IO.print(check_case([4n, 4n, 4n, 4n]))
    IO.print(check_case([1n, 2n, 1n, 2n, 1n]))
    IO.print(check_case([3n, 3n, 8n, 8n, 8n, 1n, 9n, 9n]))
