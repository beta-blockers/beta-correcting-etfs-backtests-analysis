"""Paired t-statistic and drawdown from the pinned issuer study."""
from math import log, sqrt


def hac(a,b):
    x=[log(v/u)-log(z/y) for u,v,y,z in zip(a,a[1:],b,b[1:])]
    if len(x)<12 or max(map(abs,x),default=0)<1e-12:return None
    n=len(x);mean=sum(x)/n;e=[v-mean for v in x];k=int(4*(n/100)**(2/9))
    var=sum(i*i for i in e)/n
    for h in range(1,k+1):var+=2*(1-h/(k+1))*sum(i*j for i,j in zip(e[h:],e))/n
    return mean/sqrt(var/n) if var>0 else None
def risk(x):
    hi=100;dd=0
    for val in x:hi=max(hi,val);dd=min(dd,val/hi-1)
    return dd
