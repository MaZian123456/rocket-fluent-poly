/* Optional diagnostic for Fluent 2022 R1, double precision, one compute rank.
 * Use only with Face_Warp available in the installed Fluent headers.
 */
#include "udf.h"
#include "grid.h"

DEFINE_ON_DEMAND(inspect_warp)
{
#if !RP_HOST
    Domain *domain = Get_Domain(1);
    Thread *t;
    face_t f;
    unsigned int high = 0, quads = 0, invalid = 0, examined = 0;
    real largest = 0.0;
    thread_loop_f(t, domain)
    {
        begin_f_loop(f, t)
        {
            int n = F_NNODES(f, t);
            if (n >= 4) {
                real w = Face_Warp(f, t);
                if (!(w >= 0.0 && w < 1.e30)) { ++invalid; }
                else {
                    ++examined;
                    if (w > largest) largest = w;
                    if (w >= .5) {
                        ++high;
                        if (n == 4) ++quads;
                    }
                }
            }
        }
        end_f_loop(f, t)
    }
    if (invalid || !examined) {
        Message("Warp study unavailable, examined %u invalid %u\n", examined, invalid);
    } else {
        Message("Warp study over 0.5 %u quads %u max %.10g examined %u\n",
                high, quads, largest, examined);
    }
#endif
}
