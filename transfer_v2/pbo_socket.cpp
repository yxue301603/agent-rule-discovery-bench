// Linux arm64 only. Two separate containers, one synchronous local stream.
// No objective, target or function ID is mounted in the candidate container.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <vector>
#include "IOHprofiler_PBO_suite.hpp"

static bool transfer(int fd, void* data, size_t n, bool output) {
    char* p = static_cast<char*>(data);
    while (n) {
        ssize_t done = output ? send(fd,p,n,MSG_NOSIGNAL) : read(fd,p,n);
        if (done <= 0) return false;
        n -= done;
        p += done;
    }
    return true;
}

int main(int argc, char** argv) {
    if (argc != 6) return 2;
    int f=std::stoi(argv[1]), n=std::stoi(argv[2]), i=std::stoi(argv[3]);
    int cap=std::stoi(argv[4]);
    double target=std::stod(argv[5]);
    if (f < 1 || f==3 || f>17 || (n!=16 && n!=64 && n!=100 && n!=625) ||
        !((i>=1 && i<=6)||(i>=51 && i<=55)) || cap!=(n==625 ? 5 : 100)*n*n) return 3;
    PBO_suite suite({f},{i},{n});
    auto p=suite.get_problem(f,i,n);
    sockaddr_un addr{};
    addr.sun_family=AF_UNIX;
    std::strcpy(addr.sun_path,"/wire/oracle.sock");
    int server=socket(AF_UNIX,SOCK_STREAM,0);
    if (server<0 || bind(server,reinterpret_cast<sockaddr*>(&addr),sizeof(addr)) ||
        chmod(addr.sun_path,0666) || listen(server,1)) return 4;
    std::cout << "ready" << std::endl;
    // A local start-up check before the actor connects, not a solver limit.
    pollfd waiting{server, POLLIN, 0};
    if (poll(&waiting,1,90000)<=0) return 5;
    int fd=accept(server,nullptr,nullptr);
    if (fd<0) return 6;
    uint32_t header[2]={static_cast<uint32_t>(n),static_cast<uint32_t>(cap)};
    if (!transfer(fd,header,sizeof(header),true)) return 7;
    std::vector<unsigned char> request((n+7)/8);
    std::vector<int> bits(n);
    double best=-INFINITY, raw_best=-INFINITY;
    int count=0, first=0;
    auto begin=std::chrono::steady_clock::now();
    while (count<cap) {
        unsigned char more;
        if (!transfer(fd,&more,1,false)) return 8;
        if (!more) break;
        if (more!=1 || !transfer(fd,request.data(),request.size(),false)) return 9;
        if (request.back() & ((1<<((8-n%8)%8))-1)) return 10;
        for (int j=0;j<n;++j) bits[j]=(request[j/8]>>(7-j%8))&1;
        double y=p->evaluate(bits);
        double raw=p->IOHprofiler_get_raw_objectives()[0];
        if (!std::isfinite(y) || !std::isfinite(raw) ||
            p->IOHprofiler_get_evaluations()!=++count) return 11;
        if (!first && raw>=target) first=count;
        best=std::max(best,y);
        raw_best=std::max(raw_best,raw);
        if (!transfer(fd,&y,sizeof(y),true)) return 12;
    }
    double elapsed=std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count();
    char end;
    if (count==0 || read(fd,&end,1)!=0) return 13;
    close(fd);
    close(server);
    std::cout << std::setprecision(17)
              << "{\"calls\":" << count << ",\"seconds\":" << elapsed
              << ",\"first_hit\":" << first << ",\"best_external\":" << best
              << ",\"best_internal\":" << raw_best << "}" << std::endl;
}
