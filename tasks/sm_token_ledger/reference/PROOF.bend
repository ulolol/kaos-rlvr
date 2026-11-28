import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def add_zero(a: Nat) -> {a == Nat.add(a, 0n) : Nat}:
  match a:
    case 0n:
      {==}
    case 1n+p:
      %add_zero(p) : {1n+p == 1n+_ : Nat}
      {==}

def add_succ(a: Nat, b: Nat) -> {1n+Nat.add(a, b) == Nat.add(a, 1n+b) : Nat}:
  match a:
    case 0n:
      {==}
    case 1n+p:
      %add_succ(p, b) : {1n+1n+Nat.add(p, b) == 1n+_ : Nat}
      {==}

def spend_step(m: Maybe<&2, Nat>, b1: Nat, +sp: Nat, +a1: Nat)
  -> {1n+Spec.total(Main.apply_spend(b1, sp, a1, m)) == Spec.total(Main.apply_spend(1n+b1, sp, 1n+a1, m)) : Nat}:
  match m:
    case None{}:
      {==}
    case Some{+rem}:
      %add_succ(sp, a1) : {1n+Nat.add(rem, Nat.add(sp, a1)) == Nat.add(rem, _) : Nat}
      %add_succ(rem, Nat.add(sp, a1)) : {1n+Nat.add(rem, Nat.add(sp, a1)) == _ : Nat}
      {==}

def spend_conserves(+bal: Nat, +amt: Nat, +sp: Nat)
  -> {Nat.add(bal, sp) == Spec.total(Main.apply_spend(bal, sp, amt, Spec.sub_opt(bal, amt))) : Nat}:
  match bal amt:
    case bal0 0n:
      %add_zero(sp) : {Nat.add(bal0, sp) == Nat.add(bal0, _) : Nat}
      {==}
    case 0n 1n+a1:
      {==}
    case 1n+b1 1n+a1:
      %spend_step(Spec.sub_opt(b1, a1), b1, sp, a1) : {1n+Nat.add(b1, sp) == _ : Nat}
      %spend_conserves(b1, a1, sp) : {1n+Nat.add(b1, sp) == 1n+_ : Nat}
      {==}

def refund_step(m: Maybe<&2, Nat>, +bal: Nat, +s1: Nat, +a1: Nat)
  -> {1n+Spec.total(Main.apply_refund(bal, s1, a1, m)) == Spec.total(Main.apply_refund(bal, 1n+s1, 1n+a1, m)) : Nat}:
  match m:
    case None{}:
      add_succ(bal, s1)
    case Some{rem}:
      %add_succ(bal, a1) : {1n+Nat.add(Nat.add(bal, a1), rem) == Nat.add(_, rem) : Nat}
      {==}

def refund_conserves(+sp: Nat, +amt: Nat, +bal: Nat)
  -> {Nat.add(bal, sp) == Spec.total(Main.apply_refund(bal, sp, amt, Spec.sub_opt(sp, amt))) : Nat}:
  match sp amt:
    case sp0 0n:
      %add_zero(bal) : {Nat.add(bal, sp0) == Nat.add(_, sp0) : Nat}
      {==}
    case 0n 1n+a1:
      {==}
    case 1n+s1 1n+a1:
      %refund_step(Spec.sub_opt(s1, a1), bal, s1, a1) : {Nat.add(bal, 1n+s1) == _ : Nat}
      %refund_conserves(s1, a1, bal) : {Nat.add(bal, 1n+s1) == 1n+_ : Nat}
      %add_succ(bal, s1) : {_ == 1n+Nat.add(bal, s1) : Nat}
      {==}

def Laws.step_conserves(s, a):
  match s a:
    case Spec.State{+bal, +sp} Spec.Spend{+amt}:
      Equal.sym(Nat, Nat.add(bal, sp), Spec.total(Main.apply_spend(bal, sp, amt, Spec.sub_opt(bal, amt))), spend_conserves(bal, amt, sp))
    case Spec.State{+bal, +sp} Spec.Refund{+amt}:
      Equal.sym(Nat, Nat.add(bal, sp), Spec.total(Main.apply_refund(bal, sp, amt, Spec.sub_opt(sp, amt))), refund_conserves(sp, amt, bal))

def Laws.replay_conserves(acts, s):
  match acts:
    case Nil{}:
      {==}
    case +h <> t:
      +s0 = s
      %Equal.sym(Nat, Spec.total(Main.replay(t, Main.apply(s0, h))), Spec.total(Main.apply(s0, h)), Laws.replay_conserves(t, Main.apply(s0, h))) : {_ == Spec.total(s0) : Nat}
      Laws.step_conserves(s0, h)

def sub_opt_zero(rem: Nat) -> {Spec.sub_opt(rem, 0n) == Some{rem} : Maybe<&2, Nat>}:
  match rem:
    case 0n:
      {==}
    case 1n+r:
      {==}

def sub_opt_add(amt: Nat, rem: Nat) -> {Spec.sub_opt(Nat.add(amt, rem), amt) == Some{rem} : Maybe<&2, Nat>}:
  match amt:
    case 0n:
      sub_opt_zero(rem)
    case 1n+p:
      sub_opt_add(p, rem)

def Laws.spend_exact(amt, rem, sp):
  %Equal.sym(Maybe<&2, Nat>, Spec.sub_opt(Nat.add(amt, rem), amt), Some{rem}, sub_opt_add(amt, rem)) : {Main.apply_spend(Nat.add(amt, rem), sp, amt, _) == Spec.State{rem, Nat.add(sp, amt)} : Spec.State}
  {==}

def Laws.refund_exact(amt, bal, rem):
  %Equal.sym(Maybe<&2, Nat>, Spec.sub_opt(Nat.add(amt, rem), amt), Some{rem}, sub_opt_add(amt, rem)) : {Main.apply_refund(bal, Nat.add(amt, rem), amt, _) == Spec.State{Nat.add(bal, amt), rem} : Spec.State}
  {==}
