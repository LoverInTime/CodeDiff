def f(x0, x1, x2, x3):
    y = 0
    y = y + 1
    if x0 > 0: y = y + 1
    if x1 > 0: y = y + 2
    if x2 > 0: y = y + 4
    if x3 > 0: y = y + 8
    return y+y
