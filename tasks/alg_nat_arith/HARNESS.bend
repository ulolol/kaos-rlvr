# Deterministic dual-target (Native C & JS) harness

import Base
import ./main.bend as Main

def main() -> IO(Unit):
  do IO<Unit>:
    IO.print(Nat.show(Main.add(0n, 0n)))
    IO.print(Nat.show(Main.add(0n, 7n)))
    IO.print(Nat.show(Main.add(7n, 0n)))
    IO.print(Nat.show(Main.add(13n, 29n)))
    IO.print(Nat.show(Main.mul(0n, 9n)))
    IO.print(Nat.show(Main.mul(9n, 0n)))
    IO.print(Nat.show(Main.mul(13n, 1n)))
    IO.print(Nat.show(Main.mul(12n, 11n)))
