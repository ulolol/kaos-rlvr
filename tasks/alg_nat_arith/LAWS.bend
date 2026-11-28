# Human-owned laws for Natural Number Arithmetic

import Base
import ./SPEC.bend as Spec
import ./main.bend as Main

law add_zero:
  for x: Nat
  {Main.add(x, 0n) == x : Nat}

law add_succ:
  for a: Nat
  for b: Nat
  {Main.add(1n+a, b) == 1n+Main.add(a, b) : Nat}

law add_comm:
  for +a: Nat
  for +b: Nat
  {Main.add(a, b) == Main.add(b, a) : Nat}

law mul_zero:
  for a: Nat
  {Main.mul(a, 0n) == 0n : Nat}

law mul_one:
  for a: Nat
  {Main.mul(a, 1n) == a : Nat}

law mul_succ:
  for a: Nat
  for +b: Nat
  {Main.mul(1n+a, b) == Main.add(b, Main.mul(a, b)) : Nat}
