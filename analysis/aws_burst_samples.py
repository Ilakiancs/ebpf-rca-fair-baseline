"""Exploratory (added after review): did the burst victim get RTT samples during each burst?

For every valid burst run of Blocks R, N and X: the 1 s rows of the victim that overlap a burst, the
share of them with an eBPF srtt (and ss1) value, how many bursts had at least one srtt sample, and the
victim pod's network traffic before injection. Writes results-aws/burst_samples.csv.
Usage: python3 aws_burst_samples.py   (from the pilot directory)
"""
import sys,glob,json,re
import pandas as pd, numpy as np
rows=[]
for block in ['results-aws','results-aws-ns','results-aws-x']:
    for r in sorted(glob.glob(f'{block}/2026*bdelay*')):
        lab=json.load(open(f'{r}/label.json'))
        if not lab.get('valid'): continue
        log=open(f'{r}/inject.log').read()
        dur,per=map(float,re.search(r'for ([\d.]+)s every ([\d.]+)s',log).groups()); nb=int(re.search(r'(\d+) bursts',log).group(1))
        t0=lab['inject_time']; v=lab['service']
        d=pd.read_csv(f'{r}/metrics.csv.gz'); d=d[d.service==v]
        p=d.pivot_table(index='time',columns='metric',values='value',aggfunc='max')
        bursts=np.array([t0+k*per for k in range(nb)])
        t=p.index.to_numpy()
        ov=np.array([((ti-1<bursts+dur)&(ti>bursts)).any() for ti in t])
        srtt=p.get('ebpf_srtt_max_us'); ss1=p.get('ss1_rtt_max_ms')
        rows.append({'block':block,'victim':v,'level':lab['level'],'burst_secs':int(ov.sum()),
          'srtt_cover':float(srtt[ov].notna().mean()),'ss1_cover':float(ss1[ov].notna().mean()) if ss1 is not None else np.nan,
          'kBps':float((p.loc[t<t0,['net_rx_bps','net_tx_bps']].sum(axis=1)).median()/1000),
          'bursts_hit':int(sum(((t-1<b+dur)&(t>b)&p['ebpf_srtt_max_us'].notna().to_numpy()).any() for b in bursts)),'nb':nb})
df=pd.DataFrame(rows)
pd.set_option('display.width',200)
print(df.groupby('block')[['burst_secs','srtt_cover','ss1_cover','kBps']].median().round(2))
print(df.groupby('block').apply(lambda g:(g.bursts_hit/g.nb).min()).rename('min_frac_bursts_with_victim_srtt'))
print(df.groupby(['block','victim']).kBps.median().round(0).to_string())
df.to_csv("results-aws/burst_samples.csv",index=False)
