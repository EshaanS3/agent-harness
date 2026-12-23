from fractions import Fraction


def scale(ingredients, servings, target_servings):
    amounts = {}
    for name, value in ingredients:
        amounts[name] = amounts.get(name, Fraction(0)) + Fraction(value)
    ratio = Fraction(target_servings, servings)
    return [(name, str(amount * ratio)) for name, amount in amounts.items()]
