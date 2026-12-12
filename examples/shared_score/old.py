def qualifies(score, bonus):
    if score < 0:
        return False
    total = score
    if bonus > 0:
        total = total + 1
    return total >= 10
