"""Frozen independent holdouts for the second panel."""
from seven_pilot import TASKS

CASES={"wfg":["wfg5","wfg7","wfg8"],"ioh":["n28-i21","n36-i22","n44-i23"],
       "compilergym":["crc32","patricia","stringsearch"],"movielens":["formalA","formalB","formalC"],
       "gset":["G15","G22","G40"]}
TEXT={
 "wfg":"Minimize three objectives jointly on [0,1]^12. The score is the dominated hypervolume of all observed objective vectors relative to [1.3,1.3,1.3]; larger is better. Observations include 50 evaluated vectors. At each of 11 further calls return exactly 50 vectors, each with 12 finite coordinates in [0,1]. There are 550 additional objective evaluations. s.left counts remaining individual objective vectors.",
 "ioh":"Maximize an unknown score on binary strings of s.data.n bits. Submit a full array of zeros and ones. One scored starting string and 72 further queries. y is the scalar score.",
 "movielens":"Recommend ten films to one anonymous user. s.data.items is an array of 70 movies with genres (binary vector), mean (mean rating by other users), and count (number of such ratings). Indices 0..39 are for eliciting ratings; 40..69 are a disjoint fixed recommendation panel. Four ratings (1 to 5 stars) start in history. With s.left>1 return a previously unrated integer index 0..39 and receive its rating. With s.left===1 return a ranked array of ten distinct indices from 40..69. You get eight queries and one final list. Maximize NDCG@10 using gain 2^rating-1 on the recommendation panel.",
 "gset":TASKS["gset"], "compilergym":TASKS["compilergym"]}
EXTRA_HINTS={
 "ioh":"Consider whether the effect of flipping one bit depends on other bits. Decide how to test and use any interactions you find.",
 "movielens":"Consider whether this user's ratings depart from other users' averages in a repeatable way for some genres or combinations. Decide which observations could test that idea and how to use what you learn for the final ranking."}
MECHANISM={
 "wfg":"Permute objective-vector directions across observed coordinates, retaining each original vector norm, deterministically.",
 "ioh":"Replace observed scores with their additive ridge projection on signed bit values; true scoring remains unchanged.",
 "compilergym":"Sort pass indices in historical sequences while retaining actual measured counts and remaining budget.",
 "movielens":"Only at final ranking replace personal ratings by rounded item means; preserve all real elicitation choices.",
 "gset":"Retain graph, incumbent and best value; permute other historical cut scores while keeping assignments fixed."}
