"""Ideal shared supply, DC capacitor and optional hysteretic shunt for simultaneous signed branch powers."""


def netlist(w, shunt, dt, bin_size, initial_v):
    # Average across each bin, preserving the signed work of each branch.
    n = w.shape[1]
    count = "four" if n == 4 else str(n)
    branch_currents = " ".join(f"i(vs{k + 1})" for k in range(n))
    bins = []
    at = 0.0
    for i in range(0, len(w), bin_size):
        group = w[i : i + bin_size]
        duration = len(group) * dt
        bins.append((at, duration, group.sum(axis=0) / duration))
        at += duration
    lines = [
        f"CHD {count}-drive DC link; conditional simulation with illustrative component values",
        f"Clink link 0 2200u IC={initial_v}",
        "Bsource 0 src I=max(48-V(link),0)/0.01",
        "Vfeed src link 0",
        "Vdump link top 0",
        "Rload top bottom 220",
    ]
    if shunt:
        lines += [
            "Sbr bottom 0 link 0 brake",
            ".model brake SW(Ron=0.05 Roff=1e10 Vt=51.5 Vh=0.5)",
        ]
    else:
        lines += ["Ropen bottom 0 1e10"]
    for j in range(n):
        k = j + 1
        lines.append(f"Vp{k} p{k} 0 PWL(")
        for t, dur, p in bins:
            lines.append(f"+ {t:.9f} {p[j]:.12g} {t + dur - 1e-8:.9f} {p[j]:.12g}")
        lines.extend(
            [
                f"+ {at:.9f} {bins[-1][2][j]:.12g})",
                f"Vs{k} link d{k} 0",
                f"Bdrive{k} d{k} 0 I=V(p{k})/max(1,V(d{k}))",
            ]
        )
    lines.extend(
        [
            ".options reltol=1e-6 abstol=1e-10 method=gear",
            ".control",
            "set wr_singlescale",
            f"tran 0.0002 {at:.9f} 0 0.0002 uic",
            "set numdgt=15",
            f"wrdata measurements.dat v(link) i(vfeed) {branch_currents} i(vdump)",
            "quit",
            ".endc",
            ".end",
        ]
    )
    return "\n".join(lines) + "\n"
