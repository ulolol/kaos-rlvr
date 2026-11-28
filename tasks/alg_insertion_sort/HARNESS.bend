# Deterministic dual-target (Native C & JS) harness for Insertion Sort

import Base
import ./main.bend as Main

def join_nats(xs: List<&2, Nat>) -> String:
  match xs:
    case Nil{}:
      ""
    case h <> t:
      match t:
        case Nil{}:
          Nat.show(h)
        case h2 <> t2:
          Nat.show(h) ++ "," ++ join_nats(h2 <> t2)

def show_list(xs: List<&2, Nat>) -> String:
  match xs:
    case Nil{}:
      "Nil"
    case h <> t:
      "[" ++ join_nats(h <> t) ++ "]"

def main() -> IO(Unit):
  do IO<Unit>:
    IO.print(show_list(Main.sort(Nil{})))
    IO.print(show_list(Main.sort([7n])))
    IO.print(show_list(Main.sort([1n, 2n, 3n])))
    IO.print(show_list(Main.sort([5n, 4n, 3n, 2n, 1n])))
    IO.print(show_list(Main.sort([5n, 2n, 9n, 1n, 5n, 0n, 2n])))
