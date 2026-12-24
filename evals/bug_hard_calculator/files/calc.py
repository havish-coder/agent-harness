"""A small calculator: + - * / ^, brackets and a leading minus."""
import re


def tokens(text):
    return re.findall(r"\d+\.?\d*|[-+*/^()]", text)


class Parser:
    def __init__(self, text):
        self.items = tokens(text)

    def peek(self):
        return self.items[0] if self.items else None

    def take(self):
        return self.items.pop(0)

    def expression(self):
        value = self.term()
        while self.peek() in ("+", "-"):
            if self.take() == "+":
                value += self.term()
            else:
                value -= self.expression()
        return value

    def term(self):
        value = self.power()
        while self.peek() in ("*", "/"):
            if self.take() == "*":
                value *= self.power()
            else:
                value /= self.power()
        return value

    def power(self):
        value = self.atom()
        while self.peek() == "^":
            self.take()
            value = value ** self.atom()
        return value

    def atom(self):
        item = self.take()
        if item == "-":
            return -self.atom()
        if item == "(":
            value = self.expression()
            self.take()
            return value
        return float(item)


def calculate(text):
    return Parser(text).expression()
