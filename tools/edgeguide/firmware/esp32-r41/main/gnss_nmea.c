#include "gnss_nmea.h"
#include <ctype.h>
#include <stdlib.h>
#include <string.h>

static int hex(char c) {
    if(c>='0'&&c<='9')return c-'0';
    if(c>='A'&&c<='F')return c-'A'+10;
    if(c>='a'&&c<='f')return c-'a'+10;
    return -1;
}
static bool coord(const char *s,const char *hem,int deg,int bound,double *out) {
    const size_t whole=(size_t)deg+2;
    const size_t n=strlen(s);
    if(n<whole || (n>whole&&(s[whole]!='.'||n==whole+1)))return false;
    for(size_t i=0;i<n;i++)if(i!=whole&&!isdigit((unsigned char)s[i]))return false;
    if(strlen(hem)!=1 || !strchr(deg==2?"NS":"EW",*hem))return false;
    int degrees=0;for(int j=0;j<deg;j++)degrees=degrees*10+s[j]-'0';
    double minutes=strtod(s+deg,NULL);
    if(minutes>=60||degrees>bound||(degrees==bound&&minutes>0))return false;
    *out=(degrees+minutes/60.0)*((*hem=='S'||*hem=='W')?-1:1);
    return true;
}
bool eg_rmc(const char *line,bool *valid,double *lat,double *lon) {
    if(*line!='$')return false;
    const char *star=strchr(line,'*');
    if(!star || strlen(star)!=3 || star-line<8 || star-line>=120)return false;
    const int a=hex(star[1]),b=hex(star[2]);unsigned sum=0;
    for(const char *s=line+1;s<star;s++)sum^=(unsigned char)*s;
    if(a<0||b<0||sum!=(unsigned)(a*16+b)||memcmp(line+3,"RMC,",4))return false;
    char fields[120];size_t n=(size_t)(star-(line+7));
    memcpy(fields,line+7,n);fields[n]=0;
    char *part[6]={fields};
    for(int i=1;i<6;i++){char *p=strchr(part[i-1],',');if(!p)return false;*p=0;part[i]=p+1;}
    char *p=strchr(part[5],',');if(!p)return false;*p=0;
    *valid=!strcmp(part[1],"A")&&coord(part[2],part[3],2,90,lat)&&coord(part[4],part[5],3,180,lon);
    return true;
}
