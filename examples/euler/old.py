def solution(n):
    """Returns the difference between the sum of the squares of the first n
    natural numbers and the square of the sum.

    >>> solution(10)
    2640
    >>> solution(15)
    13160
    >>> solution(20)
    41230
    >>> solution(50)
    1582700
    """
    suma = n * (n + 1) / 2
    suma **= 2
    sumb = n * (n + 1) * (2 * n + 1) / 6
    return int(suma - sumb)
