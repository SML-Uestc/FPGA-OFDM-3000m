"""Write 12 independent reference frames, covering 65535 -> 0."""
from pathlib import Path
from check_dac import reference

if __name__ == "__main__":
    with Path("prbs_expected.mem").open("w", encoding="ascii") as target:
        for n in range(65532, 65544):
            print("".join(map(str, reference(n % 65536)[0])), file=target)
