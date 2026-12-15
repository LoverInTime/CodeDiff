def shipping(amount: int, member: int) -> int:
    """运费规则示例。订单金额按元计，会员包邮。"""
    if amount < 0:
        return -1
    if member:
        return 0
    if amount >= 109:
        return 0
    return 8
