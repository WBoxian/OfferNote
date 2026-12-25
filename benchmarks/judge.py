"""Run real Docker submissions. Input contains no personal code or materials."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.judge import Submission, grade  # noqa: E402

PEAK = {
    "python": """n,k=map(int,input().split())
a=list(map(int,input().split()))
s=b=sum(a[:k])
for i in range(k,n):
    s+=a[i]-a[i-k]
    b=max(b,s)
print(b)""",
    "javascript": r"""const [n,k,...a] = require("fs").readFileSync(0,"utf8").trim().split(/\s+/).map(Number);
let s=a.slice(0,k).reduce((p,x)=>p+x,0), b=s;
for(let i=k;i<n;i++){s+=a[i]-a[i-k];b=Math.max(s,b)}
console.log(b);""",
    "cpp": """#include <iostream>
#include <vector>
#include <algorithm>
using namespace std;
int main(){int n,k;cin>>n>>k;vector<int>a(n);int s=0;
for(int i=0;i<n;i++){cin>>a[i];if(i<k)s+=a[i];}
int b=s;for(int i=k;i<n;i++){s+=a[i]-a[i-k];b=max(s,b);}cout<<b;}""",
    "java": """import java.util.*;
public class Main {
  public static void main(String[] args){
    Scanner in=new Scanner(System.in);int n=in.nextInt(),k=in.nextInt(),s=0;
    int[] a=new int[n];for(int i=0;i<n;i++){a[i]=in.nextInt();if(i<k)s+=a[i];}
    int b=s;for(int i=k;i<n;i++){s+=a[i]-a[i-k];b=Math.max(b,s);}System.out.println(b);
  }
}""",
}
TREND = {
    "python": """n=int(input())
a=list(map(int,input().split()))
start=best=0
for i in range(n):
    if i and a[i]<a[i-1]:start=i
    best=max(best,i-start+1)
print(best)""",
    "javascript": r"""const [n,...a]=require("fs").readFileSync(0,"utf8").trim().split(/\s+/).map(Number);
let best=1, start=0;
for(let i=1;i<n;++i){if(a[i]<a[i-1])start=i;best=Math.max(best,i-start+1);}
console.log(best);""",
    "cpp": """#include <iostream>
#include <algorithm>
int main(){int n,p=0,x,start=0,best=1;std::cin>>n;
for(int i=0;i<n;++i){std::cin>>x;if(i&&x<p)start=i;p=x;best=std::max(best,i-start+1);}
std::cout<<best;}""",
    "java": """import java.util.*;
public class Main { public static void main(String[] args){
Scanner s=new Scanner(System.in);int n=s.nextInt(),prev=0,start=0,best=1;
for(int i=0;i<n;++i){int x=s.nextInt();if(i>0&&x<prev)start=i;prev=x;best=Math.max(best,i-start+1);}
System.out.println(best);}}""",
}
UNIQUE = {
    "python": """n=int(input())
a=list(map(int,input().split()))
window=set()
start=best=0
for x in a:
    while x in window:
        window.remove(a[start])
        start+=1
    window.add(x)
    best=max(best,len(window))
print(best)""",
    "javascript": r"""const [n,...a]=require("fs").readFileSync(0,"utf8").trim().split(/\s+/).map(Number);
const seen=new Set();let best=0,start=0;
for(const x of a){while(seen.has(x))seen.delete(a[start++]);seen.add(x);best=Math.max(seen.size,best);}
console.log(best);""",
    "cpp": """#include <iostream>
#include <algorithm>
#include <set>
#include <vector>
int main(){int n,start=0,best=0;std::cin>>n;std::set<int>s;std::vector<int>a(n);
for(int i=0;i<n;++i){std::cin>>a[i];while(s.count(a[i]))s.erase(a[start++]);
s.insert(a[i]);best=std::max(best,(int)s.size());}std::cout<<best;}""",
    "java": """import java.util.*;
public class Main {public static void main(String[] args){
Scanner in=new Scanner(System.in);int n=in.nextInt(),best=0,start=0;int[] a=new int[n];
Set<Integer> s=new HashSet<>();
for(int i=0;i<n;i++){a[i]=in.nextInt();while(s.contains(a[i]))s.remove(a[start++]);
s.add(a[i]);best=Math.max(s.size(),best);}System.out.println(best);}}""",
}
SOLUTIONS = {"peak": PEAK, "trend": TREND, "unique": UNIQUE}
BAD = {
    "wrong_answer": ("python", "print(0)"),
    "runtime_error": ("python", "print(1/0)"),
    "compile_error": ("cpp", "int main( {"),
    "time_limit": ("python", "import time; time.sleep(4)"),
    "output_limit": ("python", "print('x'*9000)"),
}

if __name__ == "__main__":
    rows = []
    for problem, expected, lang, code in [
        (problem, "accepted", lang, code)
        for problem, solutions in SOLUTIONS.items()
        for lang, code in solutions.items()
    ] + [("peak", k, *v) for k, v in BAD.items()]:
        result = grade(
            Submission(problem=problem, language=lang, source=code, seed=20261225)
        )
        print(problem, lang, expected, result["verdict"], result["passed"], flush=True)
        assert result["verdict"] == expected
        rows.append(
            {
                k: v
                for k, v in result.items()
                if k not in {"message", "input", "expected", "actual"}
            }
        )
    Path(__file__).with_name("judge-results.json").write_text(
        json.dumps(rows, indent=2) + "\n", encoding="utf-8"
    )
