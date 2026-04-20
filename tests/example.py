import os
import mincomp

example = mincomp.fromFiles('example', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'example.cpp'))


a = [1, 2, 3, 4]
b = [10, 20, 30, 40]

print(a)
print(b)
result = example.add_lists(a, b)
print("Result:", result)

b.pop()
print(b)
result = example.add_lists(a, b)
print("Result:", result)