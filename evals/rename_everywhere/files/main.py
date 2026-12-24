import stock
from stock.alerts import low

if __name__ == "__main__":
    print(stock.get_data("bolt"), low("bolt"), low("nut"))
