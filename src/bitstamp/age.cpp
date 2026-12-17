#include <zlib.h>
#include <cstdio>
#include <charconv>
#include <string_view>
#include <algorithm>
#include <stdexcept>
int main(int argc,char**argv){
 for(int j=1;j<argc;++j){
  gzFile g=gzopen(argv[j],"rb");if(!g)return 2;
  gzbuffer(g,1<<18);long long n=0,late=0,max_ms=0;
  char buf[65536];
  while(gzgets(g,buf,sizeof(buf))){
   std::string_view s(buf);auto i=s.find("\"microtimestamp\":\"");
   if(i==std::string_view::npos || s.back()!='\n')return 3;
   long long r,t;
   if(std::from_chars(s.data()+1,s.data()+s.size(),r).ec!=std::errc()||std::from_chars(s.data()+i+18,s.data()+s.size(),t).ec!=std::errc())return 4;
   long long a=r/1000000-t/1000;
   if(a>5000)late++;
   max_ms=std::max(a,max_ms);n++;
  }
  if(gzclose(g)!=Z_OK)return 5;
  printf("%s %lld %lld %lld\n",argv[j],n,late,max_ms);fflush(stdout);
 }
}
