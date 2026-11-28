import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def Laws.add_zero(x):
  match x:
    case 0n:
      {==}
    case 1n+p:
      {==}

def Laws.add_succ(a, b):
  {==}

def Laws.add_comm(a, b):
  match a b:
    case 0n 0n:
      {==}
    case 0n 1n+b1:
      {==}
    case 1n+a1 0n:
      {==}
    case 1n+a1 1n+b1:
      %Laws.add_comm(a1, b1) : {1n+Main.add(a1, b1) == 1n+_ : Nat}
      {==}

def Laws.mul_zero(a):
  match a:
    case 0n:
      {==}
    case 1n+p:
      {==}

def Laws.mul_one(a):
  match a:
    case 0n:
      {==}
    case 1n+p:
      {==}

def Laws.mul_succ(a, b):
  {==}
