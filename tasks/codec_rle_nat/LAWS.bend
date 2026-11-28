# Human-owned laws for Run-Length Encoding Codec

import Base
import ./SPEC.bend as Spec
import ./main.bend as Main

law encode_empty:
  {Main.encode(Nil{}) == Nil{} : List<&2, Spec.Run>}

law roundtrip:
  for +xs: List<&2, Nat>
  {Main.decode(Main.encode(xs)) == xs : List<&2, Nat>}

law encode_coalesces_pair:
  for +x: Nat
  {Main.encode([x, x]) == [Spec.Run{x, 1n}] : List<&2, Spec.Run>}
