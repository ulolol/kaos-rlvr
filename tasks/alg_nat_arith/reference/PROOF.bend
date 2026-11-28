import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def add_succ_r(a: Nat, b: Nat) -> {1n+Main.add(a, b) == Main.add(a, 1n+b) : Nat}:
  match a:
    case 0n:
      {==}
    case 1n+p:
      %add_succ_r(p, b) : {1n+1n+Main.add(p, b) == 1n+_ : Nat}
      {==}

def Laws.add_zero(x):
  match x:
    case 0n:
      {==}
    case 1n+p:
      %Laws.add_zero(p) : {1n+Main.add(p, 0n) == 1n+_ : Nat}
      {==}

def Laws.add_succ(a, b):
  {==}

def Laws.add_comm(a, b):
  match a:
    case 0n:
      Equal.sym(Nat, Main.add(b, 0n), b, Laws.add_zero(b))
    case 1n+p:
      %add_succ_r(b, p) : {1n+Main.add(p, b) == _ : Nat}
      %Laws.add_comm(p, b) : {1n+Main.add(p, b) == 1n+_ : Nat}
      {==}

def Laws.mul_zero(a):
  match a:
    case 0n:
      {==}
    case 1n+p:
      %Laws.mul_zero(p) : {Main.add(0n, Main.mul(p, 0n)) == _ : Nat}
      {==}

def Laws.mul_one(a):
  match a:
    case 0n:
      {==}
    case 1n+p:
      %Laws.mul_one(p) : {1n+Main.mul(p, 1n) == 1n+_ : Nat}
      {==}

def Laws.mul_succ(a, b):
  {==}
