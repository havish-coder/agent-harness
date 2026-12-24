import stock
from stock.alerts import low

if __name__ == "__main__":
    print(stock.count_of("bolt"), low("bolt"), low("nut"))
