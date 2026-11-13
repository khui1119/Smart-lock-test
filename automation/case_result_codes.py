"""Use declared parameter-error codes without inventing a specific code in a range."""
import re


def parameter_error_code(rows):
    candidates = {str(row.get('code', '')).strip() for row in rows
                  if re.fullmatch(r'参数(?:异常|错误|校验失败|格式错误)[。.!！]?', str(row.get('meaning', '')).strip())}
    valid = [code for code in candidates if re.fullmatch(r'\d{6}(?:-\d{6})?', code)
             and code != '000000' and ('-' not in code or code.split('-')[0] <= code.split('-')[1])]
    return valid[0] if len(valid) == 1 else None


def matches_code(expected, actual, mode=None):
    if mode != 'range':
        return actual == expected
    bounds = re.fullmatch(r'(\d{6})-(\d{6})', str(expected))
    if not bounds:
        return actual == expected
    return bool(bounds and re.fullmatch(r'\d{6}', str(actual))
                and int(bounds[1]) <= int(actual) <= int(bounds[2]))
