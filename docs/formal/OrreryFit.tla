----------------------------- MODULE OrreryFit -----------------------------
(* desktop/peek.py and phone/peek.js. Rooms exclude the 12 px margin.
   Reflect the horizontal axis so near is on the left. Use tenths of a pixel
   for the two endpoint scales. The Python sweep covers intermediate scales. *)
EXTENDS Integers

VARIABLES near, far, up, down, capable, regime, scale, fy, ox, oy, flip
vars == <<near, far, up, down, capable, regime, scale, fy, ox, oy, flip>>
Widths == {<<88, 400>>, <<88, 466>>, <<88, 900>>, <<224, 392>>, <<256, 500>>, <<346, 346>>, <<500, 500>>}
Heights == {<<32, 424>>, <<424, 32>>, <<146, 175>>, <<172, 196>>, <<228, 228>>, <<300, 300>>, <<400, 400>>}
Min(a, b) == IF a < b THEN a ELSE b
Max(a, b) == IF a > b THEN a ELSE b

TypeOK ==
    /\ <<near, far>> \in Widths /\ <<up, down>> \in Heights /\ capable \in BOOLEAN
    /\ regime \in {"center", "shift", "below", "above", "closed"} /\ scale \in {8, 10}
    /\ fy \in -78..56 /\ ox \in 0..3460 /\ oy \in -2300..1570 /\ flip \in BOOLEAN

\* Park, reconnect or replace the renderer. Choose the largest available endpoint.
Fits(s) == 10 * (near + far) >= 692 * s
Round(s) == 10 * near >= 940 + 162 * s /\ 10 * up >= 400 + 132 * s /\ 10 * down >= 880 + 108 * s
Hung(s) == 10 * Max(up, down) >= 880 + 259 * s
Can(s) == Fits(s) /\ (Round(s) \/ Hung(s))

Park ==
    /\ \E w \in Widths, h \in Heights:
         /\ near = w[1] /\ far = w[2] /\ up = h[1] /\ down = h[2]
    /\ capable \in BOOLEAN
    /\ fy = Max(0, 88 - up) - Max(0, 110 - down)
    /\ scale = IF near >= 256 /\ up >= 172 /\ down >= 196 /\ Can(10) THEN 10 ELSE 8
    /\ ox = Max(0, 346 * scale - 10 * near)
    /\ regime = IF ~capable \/ ~Can(scale) THEN "closed"
                ELSE IF Round(scale) THEN (IF ox = 0 THEN "center" ELSE "shift")
                ELSE IF 10 * down >= 880 + 259 * scale THEN "below" ELSE "above"
    /\ oy = CASE regime = "below" -> 400 + 117 * scale
              [] regime = "above" -> -(880 + 142 * scale)
              [] OTHER -> 0
    /\ flip = (oy # 0 /\ 10 * down < 880 + 179 * scale)

\* Repeated frames use the same park-time layout. All input combinations are initial states.
Spec == Park /\ [][UNCHANGED vars]_vars
Working == up + fy >= 88 /\ down - fy >= 110
Capability == ~capable => regime = "closed"
Horizontal == regime # "closed" => 346 * scale <= Min(10 * near + ox, 10 * far - ox)
Clearance ==
    /\ regime \in {"center", "shift"} => 250 * scale - ox >= 940 + 66 * scale
    /\ regime = "below" => oy - 117 * scale >= 400
    /\ regime = "above" => oy + 142 * scale + 480 <= -400
Vertical ==
    /\ regime \in {"center", "shift"} => 10 * up >= 400 + 132 * scale /\ 10 * down >= 880 + 108 * scale
    /\ regime \in {"below", "above"} => oy - 117 * scale >= -10 * up /\ oy + 142 * scale + 480 <= 10 * down
Labels == regime # "closed" => 10 * (IF flip THEN up ELSE down) >= 880 + (IF oy = 0 THEN 108 ELSE 179) * scale
=============================================================================
