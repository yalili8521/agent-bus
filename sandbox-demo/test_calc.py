from calc import add

if add(2, 3) == 5 and add(10, 5) == 15:
    print("PASS")
else:
    print(f"FAIL: add(2,3)={add(2,3)}, add(10,5)={add(10,5)}")
