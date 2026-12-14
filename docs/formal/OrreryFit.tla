----------------------------- MODULE OrreryFit -----------------------------
(* desktop/peek.py orbit_fit and phone/peek.js. Rook is the sun: the ring stays
   centred on the loop, and only a window of it opens toward the clear sides.
   No side blocked shows the full ring, two adjacent sides a quadrant, and any
   other blocked set a half. Each side's slack is its room less the whole
   ring's need, in three bands: below NEAR, between NEAR and HOLD, and past
   HOLD. A drag moves one side one band per step. The scale fallback and the
   seat sweep are checked in Python. *)
EXTENDS Integers

VARIABLES slack, blocked
vars == <<slack, blocked>>
Sides == {"L", "R", "U", "D"}
Low == 0
Mid == 1
High == 2

\* A blocked side stays blocked until it clears HOLD; a clear side blocks below NEAR.
Block(sl, held) == {k \in Sides : sl[k] = Low \/ (sl[k] = Mid /\ k \in held)}

Init == /\ slack \in [Sides -> {Low, Mid, High}]
        /\ blocked = Block(slack, {})

Drag == \E k \in Sides, d \in {-1, 1} :
          /\ slack[k] + d \in {Low, Mid, High}
          /\ slack' = [slack EXCEPT ![k] = @ + d]
          /\ blocked' = Block(slack', blocked)

Spec == Init /\ [][Drag]_vars

TypeOK == slack \in [Sides -> {Low, Mid, High}] /\ blocked \subseteq Sides
Bands == \A k \in Sides : (slack[k] = Low => k \in blocked) /\ (slack[k] = High => k \notin blocked)
\* A side flips only at the far edge of its band, so a drag along one threshold never flickers.
Hold == [][\A k \in Sides : (k \in blocked) # (k \in blocked') => slack'[k] \in {Low, High}]_vars

Widths == {<<88, 400>>, <<88, 466>>, <<88, 900>>, <<224, 392>>, <<269, 392>>, <<275, 392>>, <<256, 500>>, <<346, 346>>, <<500, 500>>}
Heights == {<<32, 424>>, <<424, 32>>, <<146, 175>>, <<172, 196>>, <<183, 212>>, <<196, 220>>, <<228, 228>>, <<300, 300>>, <<400, 400>>}
Min(a, b) == IF a < b THEN a ELSE b
Max(a, b) == IF a > b THEN a ELSE b

Abs(a) == Max(a, -a)
Form(h) == Max(0, 88 - h[1]) - Max(0, 110 - h[2])
Working == \A h \in Heights : h[1] + Form(h) >= 88 /\ h[2] - Form(h) >= 110

\* Quarter turns before clipping to the longest contiguous run of legal seats.
Quarters == IF blocked = {} THEN 4
            ELSE IF blocked \in {{"L","U"}, {"R","U"}, {"L","D"}, {"R","D"}} THEN 1 ELSE 2
Window(mode, capable) == IF mode = "panel" \/ ~capable THEN 0 ELSE Quarters
Capability == /\ Window("panel", TRUE) = 0 /\ Window("peek", FALSE) = 0
              /\ (Window("peek", TRUE) = 4) = (blocked = {})
              /\ \A k \in Sides : blocked = {k} => Window("peek", TRUE) = 2

\* Floor the ellipse height for a conservative clearance check. RX is exact.
\* Round system extents up. Check all four extrema and four diagonal seats.
Rx(s) == 25 * s
Ry(s,f) == IF s = 10 THEN (IF f = 0 THEN 143 ELSE IF f > 0 THEN 214 ELSE 241)
           ELSE (IF f = 0 THEN 140 ELSE IF f > 0 THEN 217 ELSE 248)
Radius(s) == (66*s + 9) \div 10
Clearance == \A h \in Heights, s \in {8,10} :
    LET x == 78 + Radius(s)
        y == 40 + Radius(s) + Abs(Form(h))
    IN (10000*x*x) \div (Rx(s)^2) + (10000*y*y) \div (Ry(s,Form(h))^2) < 9999

Seats == {<<0,100>>, <<71,71>>, <<100,0>>, <<71,-71>>, <<0,-100>>, <<-71,-71>>, <<-100,0>>, <<-71,71>>}
X(a,s) == a[1]*Rx(s) \div 100
Y(a,h,s) == a[2]*(Ry(s,Form(h))+1) \div 100
Visible(w,h,s) == {a \in Seats :
    /\ X(a,s) - Radius(s) >= -w[1] /\ X(a,s) + Radius(s) <= w[2]
    /\ Y(a,h,s) - Radius(s) >= -h[1]
    /\ Y(a,h,s) + (42*s+9) \div 10 + 48 <= h[2]}
Horizontal == \A w \in Widths, h \in Heights, s \in {8,10} : \A a \in Visible(w,h,s) :
    Abs(X(a,s)) + Radius(s) <= 346*s \div 10 /\ Min(w[1]+X(a,s),w[2]-X(a,s)) >= Radius(s)
Vertical == \A w \in Widths, h \in Heights, s \in {8,10} : \A a \in Visible(w,h,s) :
    Min(h[1]+Y(a,h,s),h[2]-Y(a,h,s)) >= Radius(s)
Labels == \A w \in Widths, h \in Heights, s \in {8,10} : \A a \in Visible(w,h,s) :
    h[2]-Y(a,h,s) >= 48 + (42*s+9) \div 10
=============================================================================
