from recipe import scale


def shopping_list(ingredients, servings, target_servings):
    return [f"{quantity} {name}" for name, quantity in scale(ingredients, servings, target_servings)]
