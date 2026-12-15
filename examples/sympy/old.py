def _test_pl(fc, q, pl):
    if q > pl // 2:
        q = q - pl
    if not q:
        return False
    return fc % q == 0
