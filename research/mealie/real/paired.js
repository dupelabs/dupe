// Paired comparison on real Mealie, per the protocol: sign test, permutation (10,000), bootstrap 95% interval.
const fs=require('fs');const L=f=>fs.readFileSync(f,'utf8').trim().split('\n').map(JSON.parse);
const per=r=>{const m={};r.forEach(x=>{m[x.task]=(m[x.task]||0)+(x.passed?1:0)});return m};
const [fa,fb]=process.argv.slice(2);const A=per(L(fa)),B=per(L(fb));const T=Object.keys(A).filter(t=>t in B);
const d=T.map(t=>A[t]-B[t]);const n=T.length,sum=d.reduce((a,x)=>a+x,0);
const up=d.filter(x=>x>0).length,dn=d.filter(x=>x<0).length,m=up+dn;
const C=(n,k)=>{let r=1;for(let i=1;i<=k;i++)r=r*(n-k+i)/i;return r};let tail=0;for(let k=0;k<=Math.min(up,dn);k++)tail+=C(m,k);const sign=Math.min(1,2*tail/2**m);
let s=12345;const rnd=()=>(s=(s*1103515245+12345)%2147483648)/2147483648;
let ex=0;for(let i=0;i<10000;i++){let t=0;for(const x of d)t+=rnd()<.5?x:-x;if(Math.abs(t)>=Math.abs(sum))ex++}
const bs=[];for(let i=0;i<10000;i++){let t=0;for(let j=0;j<n;j++)t+=d[Math.floor(rnd()*n)];bs.push(100*t/(3*n))}bs.sort((a,b)=>a-b);
const pts=x=>(100*x/(3*n)).toFixed(1);
console.log(`${fa} vs ${fb}: ${T.reduce((a,t)=>a+A[t],0)} vs ${T.reduce((a,t)=>a+B[t],0)} of ${3*n}; better ${up}, worse ${dn}, same ${n-m}`);
console.log(`difference ${pts(sum)} points (95% interval ${bs[250].toFixed(1)} to ${bs[9749].toFixed(1)}); sign test p = ${sign.toPrecision(2)}; permutation p = ${((ex+1)/10001).toPrecision(2)}`);
