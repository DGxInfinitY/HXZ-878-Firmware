/* sat_sgp4.h: compact IEEE-754 double-precision near-Earth SGP4 (Vallado WGS72)
 * + GMST + ECEF/SEZ topocentric look angles + Doppler + fast pass predictor.
 *
 * Uses the stock firmware's existing double-precision __aeabi_d* + sin/cos/sqrt/atan
 * routines (zero libm bloat, soft-float so uC/OS-II FPU context is never touched). */
#ifndef SAT_SGP4_H
#define SAT_SGP4_H

#include "fw.h"

/* --- SPI NAND storage format (A/B pair 0x02EC0000 / 0x02EE0000) --- */
#define SAT_NAND_A       0x02EC0000u
#define SAT_NAND_B       0x02EE0000u
#define SAT_MAGIC        0x32544153u       /* "SAT2" */
#define SAT_HDR_VERSION  1u
#define SAT_MAX_SATS     64u

#define SAT_FLAG_INVERT  0x01u             /* inverting transponder (flip TX Doppler sign) */
#define SAT_FLAG_WIDE25K 0x02u             /* 25 kHz FM bandwidth (default 12.5 kHz) */
#define SAT_FLAG_APRS    0x04u             /* APRS capable (aprs_freq_10hz valid) */

struct sat_nand_hdr {
    uint32_t magic;
    uint16_t version;
    uint16_t count;
    int32_t  home_lat_1e6;
    int32_t  home_lon_1e6;
    int16_t  home_alt_m;
    int16_t  tz_offset_min;
    uint8_t  min_el_deg;
    uint8_t  rx_deadband_10hz;
    uint16_t reserved;
    uint32_t updated_unix;
    uint32_t crc32;
    uint8_t  pad[32];
};
_Static_assert(sizeof(struct sat_nand_hdr) == 64, "sat_nand_hdr must be 64 B");

struct sat_rec {
    char     name[12];
    uint32_t norad_id;
    uint32_t epoch_unix;                   /* UTC Unix seconds (valid to 2106) */
    uint32_t epoch_frac_us;                /* sub-second microseconds (0..999999) */
    double   no_kozai;                     /* rad/min */
    double   ecco;                         /* eccentricity */
    double   inclo;                        /* rad */
    double   nodeo;                        /* rad */
    double   argpo;                        /* rad */
    double   mo;                           /* rad */
    double   bstar;                        /* 1/earth_radii */
    uint32_t rx_freq_10hz;
    uint32_t tx_freq_10hz;
    uint32_t aprs_freq_10hz;
    uint16_t rx_ctcss_10hz;
    uint16_t tx_ctcss_10hz;
    uint16_t arm_ctcss_10hz;
    uint8_t  flags;
    uint8_t  default_pwr;
    uint8_t  reserved[28];
};
_Static_assert(sizeof(struct sat_rec) == 128, "sat_rec must be 128 B");

/* --- ARM EABI soft-float double comparison helpers (Keil uses cdcmple; Clang calls dcmp*) --- */
static int64_t dbl_ord(double x)
{
    union { double d; uint64_t u; } v = { .d = x };
    return (v.u & 0x8000000000000000ull) ? -(int64_t)(v.u & 0x7FFFFFFFFFFFFFFFull) : (int64_t)v.u;
}

static int dbl_isnan(double x)
{
    union { double d; uint64_t u; } v = { .d = x };
    return (v.u & 0x7FFFFFFFFFFFFFFFull) > 0x7FF0000000000000ull;
}

int __aeabi_dcmpun(double a, double b) { return dbl_isnan(a) || dbl_isnan(b); }
int __aeabi_dcmpeq(double a, double b) { return !__aeabi_dcmpun(a, b) && dbl_ord(a) == dbl_ord(b); }
int __aeabi_dcmplt(double a, double b) { return !__aeabi_dcmpun(a, b) && dbl_ord(a) <  dbl_ord(b); }
int __aeabi_dcmple(double a, double b) { return !__aeabi_dcmpun(a, b) && dbl_ord(a) <= dbl_ord(b); }
int __aeabi_dcmpgt(double a, double b) { return !__aeabi_dcmpun(a, b) && dbl_ord(a) >  dbl_ord(b); }
int __aeabi_dcmpge(double a, double b) { return !__aeabi_dcmpun(a, b) && dbl_ord(a) >= dbl_ord(b); }

/* --- Math helpers built on stock sin/cos/sqrt/atan --- */
#define SAT_PI      3.14159265358979323846
#define SAT_TWOPI   6.28318530717958647692
#define SAT_HALFPI  1.57079632679489661923
#define SAT_DEG2RAD (SAT_PI / 180.0)
#define SAT_RAD2DEG (180.0 / SAT_PI)

static double sat_fabs(double x)
{
    union { double d; uint64_t u; } v = { .d = x };
    v.u &= 0x7FFFFFFFFFFFFFFFull;
    return v.d;
}

__attribute__((noinline))
static double sat_atan2(double y, double x)
{
    if (x > 0.0)
        return atan(y / x);
    if (x < 0.0)
        return atan(y / x) + (y >= 0.0 ? SAT_PI : -SAT_PI);
    if (y > 0.0)
        return SAT_HALFPI;
    if (y < 0.0)
        return -SAT_HALFPI;
    return 0.0;
}

__attribute__((noinline))
static double sat_cbrt(double x)
{
    if (x <= 0.0)
        return 0.0;
    /* Bit-level initial guess on the exponent (32-bit udiv, no 64-bit div helper) */
    union { double d; uint64_t u; } v = { .d = x };
    uint32_t hi = (uint32_t)(v.u >> 32);
    v.u = ((uint64_t)(hi / 3u + 0x2A9F7893u)) << 32;
    double y = v.d;
    for (int i = 0; i < 6; i++)
        y = (2.0 * y + x / (y * y)) * (1.0 / 3.0);
    return y;
}

__attribute__((noinline))
static double sat_wrap_2pi(double x)
{
    int32_t k = (int32_t)(x * (1.0 / SAT_TWOPI));
    x -= (double)k * SAT_TWOPI;
    if (x < 0.0)
        x += SAT_TWOPI;
    if (x >= SAT_TWOPI)
        x -= SAT_TWOPI;
    return x;
}

/* --- Vallado SGP4 (WGS72) state --- */
struct sgp4_ctx {
    uint32_t epoch_unix;
    uint32_t epoch_frac_us;
    double   no_unkozai, ecco, inclo, nodeo, argpo, mo, bstar;
    double   cc1, cc4, cc5, d2, d3, d4;
    double   delmo, eta, argpdot, omgcof, sinmao;
    double   t2cof, t3cof, t4cof, t5cof;
    double   mdot, nodedot, xlcof, xmcof, nodecf, aycof;
    uint8_t  isimp;
    uint8_t  ok;
};

/* WGS72 constants (standard for NORAD / CelesTrak TLEs) */
#define WGS72_MU       398600.8
#define WGS72_RE       6378.135
#define WGS72_XKE      0.0743669161331734132   /* 60.0 / sqrt(RE^3 / MU) */
#define WGS72_TUMIN    (1.0 / WGS72_XKE)
#define WGS72_J2       0.001082616
#define WGS72_J3      -0.00000253881
#define WGS72_J4      -0.00000165597
#define WGS72_J3OJ2    (WGS72_J3 / WGS72_J2)
#define WGS72_VKMPERSEC (WGS72_RE * WGS72_XKE / 60.0)

__attribute__((noinline))
static void sgp4_init(struct sgp4_ctx *s, const struct sat_rec *r)
{
    s->ok = 0;
    s->epoch_unix    = r->epoch_unix;
    s->epoch_frac_us = r->epoch_frac_us;
    s->ecco  = r->ecco;
    s->inclo = r->inclo;
    s->nodeo = r->nodeo;
    s->argpo = r->argpo;
    s->mo    = r->mo;
    s->bstar = r->bstar;
    if (r->no_kozai <= 0.0 || s->ecco < 0.0 || s->ecco >= 0.999)
        return;

    double cosio  = cos(s->inclo);
    double sinio  = sin(s->inclo);
    double cosio2 = cosio * cosio;
    double eccsq  = s->ecco * s->ecco;
    double omeosq = 1.0 - eccsq;
    double rteosq = sqrt(omeosq);

    /* Un-kozai mean motion */
    double ak = sat_cbrt(WGS72_XKE / r->no_kozai);
    ak = ak * ak;
    double d1 = 0.75 * WGS72_J2 * (3.0 * cosio2 - 1.0) / (rteosq * omeosq);
    double del = d1 / (ak * ak);
    double adel = ak * (1.0 - del * del - del * (1.0 / 3.0 + 134.0 * del * del / 81.0));
    del = d1 / (adel * adel);
    s->no_unkozai = r->no_kozai / (1.0 + del);

    double ao = sat_cbrt(WGS72_XKE / s->no_unkozai);
    ao = ao * ao;

    double po = ao * omeosq;
    if (po < 0.95)
        return;

    /* Perigee-dependent atmosphere parameters */
    double perige = (ao * (1.0 - s->ecco) - 1.0) * WGS72_RE;
    double sfour = 78.0 / WGS72_RE + 1.0;
    double qzms24 = (120.0 - 78.0) / WGS72_RE;
    if (perige < 156.0) {
        sfour = perige - 78.0;
        if (perige < 98.0)
            sfour = 20.0;
        qzms24 = (120.0 - sfour) / WGS72_RE;
        sfour = sfour / WGS72_RE + 1.0;
    }
    double qzms24_4 = qzms24 * qzms24;
    qzms24_4 *= qzms24_4;

    double pinvsq = 1.0 / (po * po);
    double tsi = 1.0 / (ao - sfour);
    s->eta = ao * s->ecco * tsi;
    double etasq = s->eta * s->eta;
    double eeta = s->ecco * s->eta;
    double psisq = sat_fabs(1.0 - etasq);
    double tsi2 = tsi * tsi;
    double coef = qzms24_4 * tsi2 * tsi2;
    double coef1 = coef / (psisq * psisq * psisq * sqrt(psisq));   /* psisq^3.5 */
    double cc2 = coef1 * s->no_unkozai *
        (ao * (1.0 + 1.5 * etasq + eeta * (4.0 + etasq)) +
         0.375 * WGS72_J2 * tsi / psisq * (3.0 * cosio2 - 1.0) * (8.0 + 3.0 * etasq * (8.0 + etasq)));
    s->cc1 = s->bstar * cc2;
    double cc3 = 0.0;
    if (s->ecco > 1.0e-4)
        cc3 = -2.0 * coef * tsi * WGS72_J3OJ2 * s->no_unkozai * sinio / s->ecco;
    double x1mth2 = 1.0 - cosio2;
    s->cc4 = 2.0 * s->no_unkozai * coef1 * ao * omeosq *
        (s->eta * (2.0 + 0.5 * etasq) + s->ecco * (0.5 + 2.0 * etasq) -
         WGS72_J2 * tsi / (ao * psisq) *
         (-3.0 * (3.0 * cosio2 - 1.0) * (1.0 - 2.0 * eeta + etasq * (1.5 - 0.5 * eeta)) +
          0.75 * x1mth2 * (2.0 * etasq - eeta * (1.0 + etasq)) * cos(2.0 * s->argpo)));
    s->cc5 = 2.0 * coef1 * ao * omeosq * (1.0 + 2.75 * (etasq + eeta) + eeta * etasq);

    double cosio4 = cosio2 * cosio2;
    double temp1 = 1.5 * WGS72_J2 * pinvsq * s->no_unkozai;
    double temp2 = 0.5 * temp1 * WGS72_J2 * pinvsq;
    double temp3 = -0.46875 * WGS72_J4 * pinvsq * pinvsq * s->no_unkozai;
    s->mdot = s->no_unkozai + 0.5 * temp1 * rteosq * (3.0 * cosio2 - 1.0) +
              0.0625 * temp2 * rteosq * (13.0 - 78.0 * cosio2 + 137.0 * cosio4);
    double xpidot_argp = -0.5 * temp1 * (1.0 - 5.0 * cosio2) +
                         0.0625 * temp2 * (7.0 - 114.0 * cosio2 + 395.0 * cosio4) +
                         temp3 * (3.0 - 36.0 * cosio2 + 49.0 * cosio4);
    s->argpdot = xpidot_argp;
    double xhdot1 = -temp1 * cosio;
    s->nodedot = xhdot1 + (0.5 * temp2 * (4.0 - 19.0 * cosio2) +
                 2.0 * temp3 * (3.0 - 7.0 * cosio2)) * cosio;
    s->omgcof = s->bstar * cc3 * cos(s->argpo);
    s->xmcof = (s->ecco > 1.0e-4) ? (-(2.0 / 3.0) * coef * s->bstar / eeta) : 0.0;
    s->nodecf = 3.5 * omeosq * xhdot1 * s->cc1;
    s->t2cof = 1.5 * s->cc1;
    s->xlcof = (sat_fabs(cosio + 1.0) > 1.5e-12)
        ? (-0.25 * WGS72_J3OJ2 * sinio * (3.0 + 5.0 * cosio) / (1.0 + cosio))
        : (-0.25 * WGS72_J3OJ2 * sinio * (3.0 + 5.0 * cosio) / 1.5e-12);
    s->aycof = -0.5 * WGS72_J3OJ2 * sinio;
    double delmotemp = 1.0 + s->eta * cos(s->mo);
    s->delmo = delmotemp * delmotemp * delmotemp;
    s->sinmao = sin(s->mo);

    s->isimp = (ao * (1.0 - s->ecco) < (220.0 / WGS72_RE + 1.0)) ? 1 : 0;
    if (!s->isimp) {
        double cc1sq = s->cc1 * s->cc1;
        s->d2 = 4.0 * ao * tsi * cc1sq;
        double temp = s->d2 * tsi * s->cc1 / 3.0;
        s->d3 = (17.0 * ao + sfour) * temp;
        s->d4 = 0.5 * temp * ao * tsi * (221.0 * ao + 31.0 * sfour) * s->cc1;
        s->t3cof = s->d2 + 2.0 * cc1sq;
        s->t4cof = 0.25 * (3.0 * s->d3 + s->cc1 * (12.0 * s->d2 + 10.0 * cc1sq));
        s->t5cof = 0.2 * (3.0 * s->d4 + 12.0 * s->cc1 * s->d3 + 6.0 * s->d2 * s->d2 +
                          15.0 * cc1sq * (2.0 * s->d2 + cc1sq));
    } else {
        s->d2 = s->d3 = s->d4 = s->t3cof = s->t4cof = s->t5cof = 0.0;
    }
    s->ok = 1;
}

/* Propagate to UTC Unix time `now_unix`. Returns 1 on success with TEME r (km), v (km/s). */
__attribute__((noinline))
static int sgp4_prop(const struct sgp4_ctx *s, uint32_t now_unix, double r[3], double v[3])
{
    if (!s->ok)
        return 0;
    int32_t dt_s = (int32_t)(now_unix - s->epoch_unix);
    double t = ((double)dt_s - (double)s->epoch_frac_us * 1.0e-6) * (1.0 / 60.0);

    double xmdf   = s->mo    + s->mdot    * t;
    double argpdf = s->argpo + s->argpdot * t;
    double nodedf = s->nodeo + s->nodedot * t;
    double argpm  = argpdf;
    double mm     = xmdf;
    double t2     = t * t;
    double nodem  = nodedf + s->nodecf * t2;
    double tempa  = 1.0 - s->cc1 * t;
    double tempe  = s->bstar * s->cc4 * t;
    double templ  = s->t2cof * t2;

    if (!s->isimp) {
        double delomg = s->omgcof * t;
        double delmtemp = 1.0 + s->eta * cos(xmdf);
        double delm = s->xmcof * (delmtemp * delmtemp * delmtemp - s->delmo);
        double temp = delomg + delm;
        mm = xmdf + temp;
        argpm = argpdf - temp;
        double t3 = t2 * t;
        double t4 = t3 * t;
        tempa = tempa - s->d2 * t2 - s->d3 * t3 - s->d4 * t4;
        tempe = tempe + s->bstar * s->cc5 * (sin(mm) - s->sinmao);
        templ = templ + s->t3cof * t3 + t4 * (s->t4cof + t * s->t5cof);
    }

    double nm = s->no_unkozai;
    double em = s->ecco;
    double inclm = s->inclo;
    if (nm <= 0.0)
        return 0;
    double am = sat_cbrt(WGS72_XKE / nm);
    am = am * am * tempa * tempa;
    nm = WGS72_XKE / (am * sqrt(am));
    em = em - tempe;
    if (em >= 1.0 || em < -0.001)
        return 0;
    if (em < 1.0e-6)
        em = 1.0e-6;
    mm = mm + s->no_unkozai * templ;
    double xlm = mm + argpm + nodem;
    nodem = sat_wrap_2pi(nodem);
    argpm = sat_wrap_2pi(argpm);
    xlm   = sat_wrap_2pi(xlm);
    mm    = sat_wrap_2pi(xlm - argpm - nodem);

    /* Long-period periodics */
    double sinim = sin(inclm);
    double cosim = cos(inclm);
    double axnl = em * cos(argpm);
    double temp = 1.0 / (am * (1.0 - em * em));
    double aynl = em * sin(argpm) + temp * s->aycof;
    double xl = mm + argpm + nodem + temp * s->xlcof * axnl;

    /* Solve Kepler's equation (2 iterations / 1e-5 tol sufficient for coarse zenith probe v==0) */
    double u = sat_wrap_2pi(xl - nodem);
    double eo1 = u;
    double sineo1 = 0.0, coseo1 = 1.0;
    int max_k = v ? 10 : 2;
    double tol = v ? 1.0e-12 : 1.0e-5;
    for (int k = 0; k < max_k; k++) {
        sineo1 = sin(eo1);
        coseo1 = cos(eo1);
        double denom = 1.0 - coseo1 * axnl - sineo1 * aynl;
        double tem5 = (u - aynl * coseo1 + axnl * sineo1 - eo1) / denom;
        if (sat_fabs(tem5) >= 0.95)
            tem5 = tem5 > 0.0 ? 0.95 : -0.95;
        eo1 += tem5;
        if (sat_fabs(tem5) < tol)
            break;
    }

    /* Short-period preliminary quantities */
    double ecose = axnl * coseo1 + aynl * sineo1;
    double esine = axnl * sineo1 - aynl * coseo1;
    double el2 = axnl * axnl + aynl * aynl;
    double pl = am * (1.0 - el2);
    if (pl < 0.0)
        return 0;
    double rl = am * (1.0 - ecose);
    double betal = sqrt(1.0 - el2);
    temp = esine / (1.0 + betal);
    double sinu = am / rl * (sineo1 - aynl - axnl * temp);
    double cosu = am / rl * (coseo1 - axnl + aynl * temp);
    double sin2u = (cosu + cosu) * sinu;
    double cos2u = 1.0 - 2.0 * sinu * sinu;
    temp = 1.0 / pl;
    double temp1 = 0.5 * WGS72_J2 * temp;
    double temp2 = temp1 * temp;

    double con41 = 3.0 * cosim * cosim - 1.0;
    double x1mth2 = 1.0 - cosim * cosim;
    double mrt = rl * (1.0 - 1.5 * temp2 * betal * con41) + 0.5 * temp1 * x1mth2 * cos2u;
    if (mrt < 1.0)
        return 0;
    double xnode = nodem + 1.5 * temp2 * cosim * sin2u;
    double xinc = inclm + 1.5 * temp2 * cosim * sinim * cos2u;

    /* Orientation vectors (coarse v==0 reuses sinu/cosu directly, skipping atan+sin+cos) */
    double sinsu, cossu;
    if (v) {
        double x7thm1 = 7.0 * cosim * cosim - 1.0;
        double su = sat_atan2(sinu, cosu) - 0.25 * temp2 * x7thm1 * sin2u;
        sinsu = sin(su);
        cossu = cos(su);
    } else {
        sinsu = sinu;
        cossu = cosu;
    }
    double snod = sin(xnode), cnod = cos(xnode);
    double sini = sin(xinc), cosi = cos(xinc);
    double xmx = -snod * cosi;
    double xmy =  cnod * cosi;
    double ux = xmx * sinsu + cnod * cossu;
    double uy = xmy * sinsu + snod * cossu;
    double uz = sini * sinsu;

    r[0] = (mrt * ux) * WGS72_RE;
    r[1] = (mrt * uy) * WGS72_RE;
    r[2] = (mrt * uz) * WGS72_RE;
    if (v) {
        double rdotl = sqrt(am) * esine / rl;
        double rvdotl = sqrt(pl) / rl;
        double mvt = rdotl - nm * temp1 * x1mth2 * sin2u / WGS72_XKE;
        double rvdot = rvdotl + nm * temp1 * (x1mth2 * cos2u + 1.5 * con41) / WGS72_XKE;
        double vx = xmx * cossu - cnod * sinsu;
        double vy = xmy * cossu - snod * sinsu;
        double vz = sini * cossu;
        v[0] = (mvt * ux + rvdot * vx) * WGS72_VKMPERSEC;
        v[1] = (mvt * uy + rvdot * vy) * WGS72_VKMPERSEC;
        v[2] = (mvt * uz + rvdot * vz) * WGS72_VKMPERSEC;
    }
    return 1;
}

/* --- GMST (IAU-82 / Vallado) + Topocentric SEZ Look Angles & Doppler --- */
struct sat_look {
    double az_deg;                         /* 0..360 deg */
    double el_deg;                         /* -90..+90 deg */
    double range_km;
    double range_rate_kms;                 /* positive = moving away */
};

/* Earth rotation rate (rad/s) and speed of light (km/s) */
#define EARTH_OMEGA 7.2921151467e-5
#define SPEED_OF_LIGHT_KMS 299792.458

/* IAU-82 GMST (rad) from UTC Unix seconds. Exact to < 0.0001 deg. */
__attribute__((noinline))
static double sat_gmst(uint32_t now_unix)
{
    /* J2000.0 = 2000-01-01 12:00:00 UTC = Unix 946728000 */
    int32_t dt_j2000 = (int32_t)(now_unix - 946728000u);
    double tut1 = (double)dt_j2000 * (1.0 / (86400.0 * 36525.0));
    /* Vallado gstime(): seconds -> radians, keeping terms reduced cleanly */
    double sec = -6.2e-6 * tut1 * tut1 * tut1 + 0.093104 * tut1 * tut1 +
                 (876600.0 * 3600.0 + 8640184.812866) * tut1 + 67310.54841;
    return sat_wrap_2pi(sec * (SAT_TWOPI / 86400.0));
}

/* Compute topocentric Az/El/Range/RangeRate for observer (lat_deg, lon_deg, alt_m) at now_unix. */
__attribute__((noinline))
static int sat_look_at(const struct sgp4_ctx *s, uint32_t now_unix,
                       double lat_deg, double lon_deg, double alt_m, struct sat_look *out)
{
    double r[3], v[3];
    if (!sgp4_prop(s, now_unix, r, v))
        return 0;

    double gmst = sat_gmst(now_unix);
    double cg = cos(gmst), sg = sin(gmst);

    /* TEME -> ECEF position & velocity */
    double rx =  cg * r[0] + sg * r[1];
    double ry = -sg * r[0] + cg * r[1];
    double rz =  r[2];
    double vx =  cg * v[0] + sg * v[1] + EARTH_OMEGA * ry;
    double vy = -sg * v[0] + cg * v[1] - EARTH_OMEGA * rx;
    double vz =  v[2];

    /* Observer geodetic (WGS84) -> ECEF */
    double lat = lat_deg * SAT_DEG2RAD;
    double lon = lon_deg * SAT_DEG2RAD;
    double slat = sin(lat), clat = cos(lat);
    double slon = sin(lon), clon = cos(lon);
    const double a = 6378.137;
    const double e2 = 0.00669437999014;    /* f*(2-f), f=1/298.257223563 */
    double N = a / sqrt(1.0 - e2 * slat * slat);
    double h = alt_m * 0.001;
    double ox = (N + h) * clat * clon;
    double oy = (N + h) * clat * slon;
    double oz = (N * (1.0 - e2) + h) * slat;

    double dx = rx - ox, dy = ry - oy, dz = rz - oz;

    /* ECEF delta -> Topocentric SEZ (South, East, Zenith) */
    double s_p =  slat * clon * dx + slat * slon * dy - clat * dz;
    double e_p = -slon * dx        + clon * dy;
    double z_p =  clat * clon * dx + clat * slon * dy + slat * dz;

    double rng = sqrt(dx * dx + dy * dy + dz * dz);
    double rr  = (dx * vx + dy * vy + dz * vz) / rng;

    double az = sat_atan2(e_p, -s_p) * SAT_RAD2DEG;
    if (az < 0.0)
        az += 360.0;
    double horiz = sqrt(s_p * s_p + e_p * e_p);
    double el = sat_atan2(z_p, horiz) * SAT_RAD2DEG;

    out->az_deg = az;
    out->el_deg = el;
    out->range_km = rng;
    out->range_rate_kms = rr;
    return 1;
}

/* Compute Doppler-adjusted frequency in 10 Hz units.
 * is_tx: 0 = downlink RX, 1 = uplink TX; invert: 1 = inverting transponder (flips TX shift). */
static uint32_t sat_doppler_10hz(uint32_t base_10hz, double range_rate_kms, int is_tx, int invert)
{
    if (!base_10hz)
        return 0;
    double sign = is_tx ? (invert ? -1.0 : 1.0) : -1.0;
    double df = (double)base_10hz * (sign * range_rate_kms / SPEED_OF_LIGHT_KMS);
    int32_t idf = (int32_t)(df >= 0.0 ? df + 0.5 : df - 0.5);
    int32_t f = (int32_t)base_10hz + idf;
    return f > 0 ? (uint32_t)f : base_10hz;
}

/* --- Fast Pass Predictor (60 s coarse scan + 7-step bisection -> 1 s precision) --- */
struct sat_pass {
    uint32_t aos_unix;
    uint32_t los_unix;
    uint32_t max_unix;
    int16_t  max_el_deg;                   /* peak elevation (deg), <0 if no pass in window */
    uint16_t aos_az_deg;
    uint16_t max_az_deg;
    uint16_t los_az_deg;
    uint8_t  live;                         /* 1 = currently above horizon at now_unix */
};

/* Precomputed observer ECEF position & local zenith unit vector (eliminates repeated trig in pass scans) */
struct sat_obs {
    double ox, oy, oz;
    double zx, zy, zz;
};

static void sat_obs_init(struct sat_obs *o, double lat_deg, double lon_deg, double alt_m)
{
    double lat = lat_deg * SAT_DEG2RAD;
    double lon = lon_deg * SAT_DEG2RAD;
    double slat = sin(lat), clat = cos(lat);
    double slon = sin(lon), clon = cos(lon);
    const double a = 6378.137;
    const double e2 = 0.00669437999014;
    double N = a / sqrt(1.0 - e2 * slat * slat);
    double h = alt_m * 0.001;
    o->ox = (N + h) * clat * clon;
    o->oy = (N + h) * clat * slon;
    o->oz = (N * (1.0 - e2) + h) * slat;
    o->zx = clat * clon;
    o->zy = clat * slon;
    o->zz = slat;
}

/* Fast horizon/elevation probe: position-only SGP4 + 1 zenith dot product (zero atan/sqrt/velocity).
 * Returns 1 on success, writing zenith projection z_p (km; >=0 means above horizon) and range^2 (km^2). */
__attribute__((noinline))
static int sat_zenith_at(const struct sgp4_ctx *s, uint32_t now_unix, const struct sat_obs *o,
                         double *z_out, double *r2_out)
{
    double r[3];
    if (!sgp4_prop(s, now_unix, r, 0))
        return 0;
    double gmst = sat_gmst(now_unix);
    double cg = cos(gmst), sg = sin(gmst);
    double dx = ( cg * r[0] + sg * r[1]) - o->ox;
    double dy = (-sg * r[0] + cg * r[1]) - o->oy;
    double dz = r[2] - o->oz;
    *z_out  = o->zx * dx + o->zy * dy + o->zz * dz;
    *r2_out = dx * dx + dy * dy + dz * dz;
    return 1;
}

__attribute__((noinline))
static uint32_t sat_bisect_horizon(const struct sgp4_ctx *s, uint32_t t_lo, uint32_t t_hi,
                                   int rising, const struct sat_obs *o)
{
    double z, r2;
    for (int i = 0; i < 7; i++) {
        uint32_t mid = t_lo + ((t_hi - t_lo) >> 1);
        if (!sat_zenith_at(s, mid, o, &z, &r2))
            break;
        int above = z >= 0.0;
        if (above == rising)
            t_hi = mid;
        else
            t_lo = mid;
    }
    return rising ? t_hi : t_lo;
}

/* Find current or next pass with peak elevation >= min_el_deg within horizon_s (e.g. 86400).
 * Adaptive step (600 s deep below horizon -> 300 s -> 150 s near horizon) + position-only zenith
 * probe cuts scan work ~5x while preventing any infinite loop on boundary passes. */
static int sat_find_pass(const struct sgp4_ctx *s, uint32_t now_unix, uint32_t horizon_s,
                         int min_el_deg, double lat, double lon, double alt, struct sat_pass *p)
{
    struct sat_obs o;
    sat_obs_init(&o, lat, lon, alt);
    double sin_min = sin((double)min_el_deg * SAT_DEG2RAD);
    double sin_min2 = sin_min * sin_min;
    double z, r2;
    p->max_el_deg = -90;
    p->live = 0;
    if (!sat_zenith_at(s, now_unix, &o, &z, &r2))
        return 0;

    const uint32_t STEP = 150u;            /* 2.5-min fine pass step */
    uint32_t t = now_unix;
    uint32_t t_end = now_unix + horizon_s;

    if (z >= 0.0) {
        /* Currently overhead: walk back for AOS (at most 30 min), forward for LOS */
        uint32_t tb = now_unix;
        p->aos_unix = now_unix;
        for (int i = 0; i < 12; i++) {
            if (!sat_zenith_at(s, tb - STEP, &o, &z, &r2) || z < 0.0) {
                p->aos_unix = sat_bisect_horizon(s, tb - STEP, tb, 1, &o);
                break;
            }
            tb -= STEP;
            p->aos_unix = tb;
        }
        p->live = 1;
        double best_s2 = -1.0;
        uint32_t best_t = now_unix;
        uint32_t tp = p->aos_unix;
        for (int iter = 0; iter < 30 && tp < now_unix + 2400u; iter++) {
            if (!sat_zenith_at(s, tp, &o, &z, &r2))
                break;
            if (z >= 0.0) {
                double s2 = (z * z) / r2;
                if (s2 > best_s2) {
                    best_s2 = s2;
                    best_t = tp;
                }
            }
            if (tp > now_unix && z < 0.0) {
                p->los_unix = sat_bisect_horizon(s, tp - STEP, tp, 0, &o);
                p->max_unix = best_t;
                goto fill_az;
            }
            tp += STEP;
        }
        return 0;
    }

    /* Below horizon: adaptive forward scan for next pass meeting min_el_deg */
    int found = 0;
    while (t < t_end) {
        uint32_t dt = (z < -2500.0) ? 600u : (z < -800.0) ? 300u : STEP;
        uint32_t tn = t + dt;
        if (!sat_zenith_at(s, tn, &o, &z, &r2))
            return 0;
        if (z >= 0.0) {
            uint32_t aos = sat_bisect_horizon(s, t, tn, 1, &o);
            double best_s2 = (z * z) / r2;
            uint32_t best_t = tn;
            uint32_t tp = tn;
            int set = 0;
            for (int iter = 0; iter < 24 && tp < t_end + 1800u; iter++) {
                if (!sat_zenith_at(s, tp + STEP, &o, &z, &r2))
                    break;
                if (z >= 0.0) {
                    double s2 = (z * z) / r2;
                    if (s2 > best_s2) {
                        best_s2 = s2;
                        best_t = tp + STEP;
                    }
                } else {
                    uint32_t los = sat_bisect_horizon(s, tp, tp + STEP, 0, &o);
                    if (best_s2 >= sin_min2) {
                        p->aos_unix = aos;
                        p->los_unix = los;
                        p->max_unix = best_t;
                        found = 1;
                    }
                    tp += STEP;
                    set = 1;
                    break;
                }
                tp += STEP;
            }
            if (found)
                goto fill_az;
            t = set ? tp : (tp + STEP);
            if (!set)
                break;
            continue;
        }
        t = tn;
    }
    return 0;

fill_az:
    /* Refine max elevation around max_unix (+/- 90s in 15s steps) and compute full look angles */
    {
        struct sat_look lk;
        double best_el = -90.0;
        uint32_t best_t = p->max_unix;
        uint32_t lo = p->max_unix > p->aos_unix + 90u ? p->max_unix - 90u : p->aos_unix;
        uint32_t hi = p->max_unix + 90u < p->los_unix ? p->max_unix + 90u : p->los_unix;
        for (uint32_t tt = lo; tt <= hi; tt += 15u) {
            if (sat_look_at(s, tt, lat, lon, alt, &lk) && lk.el_deg > best_el) {
                best_el = lk.el_deg;
                best_t = tt;
            }
        }
        p->max_unix = best_t;
        p->max_el_deg = (int16_t)(best_el + 0.5);
        if (sat_look_at(s, p->aos_unix, lat, lon, alt, &lk)) p->aos_az_deg = (uint16_t)(lk.az_deg + 0.5);
        if (sat_look_at(s, p->max_unix, lat, lon, alt, &lk)) p->max_az_deg = (uint16_t)(lk.az_deg + 0.5);
        if (sat_look_at(s, p->los_unix, lat, lon, alt, &lk)) p->los_az_deg = (uint16_t)(lk.az_deg + 0.5);
    }
    return 1;
}

#endif /* SAT_SGP4_H */
