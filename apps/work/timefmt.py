def hm(minutes):
    """95 -> '1 h 35 min'; 60 -> '1 h'; 0 -> '0 min'."""
    minutes = int(minutes or 0)
    h, m = divmod(abs(minutes), 60)
    sign = "-" if minutes < 0 else ""
    if h and m:
        return f"{sign}{h} h {m} min"
    if h:
        return f"{sign}{h} h"
    return f"{sign}{m} min"
