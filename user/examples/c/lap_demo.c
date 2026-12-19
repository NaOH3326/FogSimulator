/* FogSim full lap demo in C99.
 *
 * Default mode follows national2025_route.h with a Frenet LQR controller,
 * camera lane correction, obstacle avoidance and optional PUT_PROC overlay.
 * --local selects the camera-only centerline follower.
 * Build and run commands are in user/README.md.
 */
#include "c_api.h"

#define STB_IMAGE_IMPLEMENTATION
#include "stb_image.h"
#include "fogsim_jpeg.h"

#ifndef FOGSIM_ROUTE_HEADER
#define FOGSIM_ROUTE_HEADER "national2025_route.h"
#endif
#include FOGSIM_ROUTE_HEADER

#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <time.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define LANE_WIDTH_M 0.45
#define CAM_MOUNT_X 0.085
#define CAM_MOUNT_Z 0.20
#define CAM_MOUNT_PITCH_DEG (-5.0)
#define CAM_HFOV_DEG 120.0
#define WHEELBASE_M 0.132
#define TRACK_WIDTH_M 0.153
#define STEERING_LIMIT_RAD 0.45
#define SERVO_DEG_PER_RAD 100.0
#define MOTOR_TAU_S 0.08
#define MOTOR_MAX_ACCEL 3.0
#define MOTOR_MAX_SPEED 3.0
#define REAR_OFFSET (0.5 * WHEELBASE_M)
#define CAR_HALF_WIDTH_M 0.090
/* Internal steering-actuator model used by the LQR state observer.  The real
 * servo is rated 300 deg/s no-load but drops with tyre load; 185 deg/s and a
 * 45 ms time constant keep the observer conservative across 195..300 deg/s. */
#define ACT_TAU_S 0.045
#define ACT_RATE_DEG_S 185.0
#define ROUTE_CURV_H 0.22
#define PROC_W 320
#define PROC_H 180
#define OB_MAX_W 640
#define OB_MAX_ROI_H 220

#define MAX_IMG_PIXELS (1280 * 720)
#define MAX_SIDE_PTS 600
#define MAX_CENTERS 1200
#define MAP_MAX 6000
#define MAP_X_MIN (-0.80)
#define MAP_X_MAX 2.20
#define MAP_Y_MAX 1.00
#define MAP_GRID_M 0.020

typedef struct {
  double cx;
  double err;
  double finish_score;
  int rows_used;
  int nraw;
  double rx[MAX_CENTERS];
  double ry[MAX_CENTERS];
  int has_target;
  double tx, ty;
  /* Camera obstacle detection (car frame: x forward, y left, metres). */
  int obstacle_found;
  double obstacle_x, obstacle_y, obstacle_w;
  double obstacle_conf;
} LaneObservation;

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int sig) { (void)sig; g_stop = 1; }

static void sleep_ms(int ms) {
  struct timespec ts;
  ts.tv_sec = ms / 1000;
  ts.tv_nsec = (long)(ms % 1000) * 1000000L;
  nanosleep(&ts, NULL);
}

static double now_sec(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (double)ts.tv_sec + 1e-9 * (double)ts.tv_nsec;
}

static double clampd(double v, double lo, double hi) {
  return v < lo ? lo : (v > hi ? hi : v);
}

static double median_double(double* a, int n) {
  /* Upper median, matching lap_demo.py::_median_fast (0-based index n/2). */
  if (n <= 0) return 0.0;
  int k = n / 2;
  int lo = 0, hi = n - 1;
  while (lo < hi) {
    double pivot = a[(lo + hi) / 2];
    int i = lo, j = hi;
    while (i <= j) {
      while (a[i] < pivot) i++;
      while (a[j] > pivot) j--;
      if (i <= j) {
        double t = a[i]; a[i] = a[j]; a[j] = t;
        i++; j--;
      }
    }
    if (k <= j) hi = j;
    else if (k >= i) lo = i;
    else break;
  }
  return a[k];
}

static double median_row(const unsigned char* g, int w) {
  int hist[256];
  for (int i = 0; i < 256; ++i) hist[i] = 0;
  for (int x = 0; x < w; ++x) hist[g[x]]++;
  int target = w / 2, acc = 0;
  for (int i = 0; i < 256; ++i) {
    acc += hist[i];
    if (acc > target) return (double)i;
  }
  return 255.0;
}

static void gaussian_blur5(const unsigned char* in, unsigned char* out,
                           int w, int h) {
  static const int k[5] = {1, 4, 6, 4, 1};
  static unsigned char tmp[MAX_IMG_PIXELS];
  for (int y = 0; y < h; ++y) {
    const unsigned char* src = in + (size_t)y * w;
    unsigned char* dst = tmp + (size_t)y * w;
    for (int x = 0; x < w; ++x) {
      int sum = 0;
      for (int j = -2; j <= 2; ++j) {
        int xx = x + j;
        if (xx < 0) xx = 0;
        if (xx >= w) xx = w - 1;
        sum += k[j + 2] * src[xx];
      }
      dst[x] = (unsigned char)((sum + 8) >> 4);
    }
  }
  for (int y = 0; y < h; ++y) {
    unsigned char* dst = out + (size_t)y * w;
    for (int x = 0; x < w; ++x) {
      int sum = 0;
      for (int j = -2; j <= 2; ++j) {
        int yy = y + j;
        if (yy < 0) yy = 0;
        if (yy >= h) yy = h - 1;
        sum += k[j + 2] * tmp[(size_t)yy * w + x];
      }
      dst[x] = (unsigned char)((sum + 8) >> 4);
    }
  }
}

typedef struct { double x, y, conf; } SidePt;
typedef struct { double x, y, conf; } Center;

/* Thick dark blob detector for camera obstacle avoidance.
 *
 * A distance transform keeps only regions thicker than ~8.5 px inside the
 * dark mask, so thin lane lines (even when projected wide near the car) are
 * rejected while a box/barrel face yields a compact component.  The blob is
 * expanded back by the 9 px core margin to estimate its ground footprint.
 */
static uint8_t ob_mask[OB_MAX_W * OB_MAX_ROI_H];
static uint16_t ob_dt[OB_MAX_W * OB_MAX_ROI_H];
static uint8_t ob_seen[OB_MAX_W * OB_MAX_ROI_H];
static int ob_stack[OB_MAX_W * OB_MAX_ROI_H];

static void detect_obstacle_dt(const unsigned char* sm, int w, int h,
                               LaneObservation* out) {
  out->obstacle_found = 0;
  out->obstacle_x = out->obstacle_y = out->obstacle_w = 0.0;
  out->obstacle_conf = 0.0;
  if (w > OB_MAX_W || h > 400) return;
  int y0 = (int)lround(h * 0.417);
  int y1 = (int)lround(h * 0.958);
  if (y1 > h - 1) y1 = h - 1;
  int rh = y1 - y0;
  if (rh < 32 || rh > OB_MAX_ROI_H) return;

  // Robust road brightness from the lower 35% of the image.
  int hist[256];
  memset(hist, 0, sizeof(hist));
  int cnt = 0;
  int hy0 = (int)(h * 0.60), hy1 = (int)(h * 0.95);
  for (int y = hy0; y < hy1; ++y)
    for (int x = 0; x < w; ++x) {
      hist[sm[(size_t)y * w + x]]++;
      cnt++;
    }
  int acc = 0, road = 0;
  for (int i = 0; i < 256; ++i) {
    acc += hist[i];
    if (acc > cnt / 2) { road = i; break; }
  }
  double drop = 0.18 * (double)road;
  if (drop < 18.0) drop = 18.0;
  int thr = (int)lround((double)road - drop);

  const int npx = w * rh;
  for (int y = 0; y < rh; ++y) {
    const unsigned char* row = sm + (size_t)(y0 + y) * w;
    uint8_t* mrow = ob_mask + (size_t)y * w;
    uint16_t* drow = ob_dt + (size_t)y * w;
    for (int x = 0; x < w; ++x) {
      int dark = row[x] < thr;
      mrow[x] = (uint8_t)dark;
      drow[x] = dark ? 30000 : 0;
    }
  }
  // Two-pass chamfer distance transform (3 orthogonal / 4 diagonal).
  for (int y = 0; y < rh; ++y) {
    for (int x = 0; x < w; ++x) {
      int i = y * w + x;
      if (!ob_mask[i]) continue;
      int d = ob_dt[i];
      if (x > 0) {
        int v = ob_dt[i - 1] + 3;
        if (v < d) d = v;
      }
      if (y > 0) {
        int v = ob_dt[i - w] + 3;
        if (v < d) d = v;
        if (x > 0) {
          v = ob_dt[i - w - 1] + 4;
          if (v < d) d = v;
        }
        if (x < w - 1) {
          v = ob_dt[i - w + 1] + 4;
          if (v < d) d = v;
        }
      }
      ob_dt[i] = (uint16_t)d;
    }
  }
  for (int y = rh - 1; y >= 0; --y) {
    for (int x = w - 1; x >= 0; --x) {
      int i = y * w + x;
      if (!ob_mask[i]) continue;
      int d = ob_dt[i];
      if (x < w - 1) {
        int v = ob_dt[i + 1] + 3;
        if (v < d) d = v;
      }
      if (y < rh - 1) {
        int v = ob_dt[i + w] + 3;
        if (v < d) d = v;
        if (x > 0) {
          v = ob_dt[i + w - 1] + 4;
          if (v < d) d = v;
        }
        if (x < w - 1) {
          v = ob_dt[i + w + 1] + 4;
          if (v < d) d = v;
        }
      }
      ob_dt[i] = (uint16_t)d;
    }
  }

  // Connected components of the thick core (distance > 8.5 px => > 25.5).
  memset(ob_seen, 0, (size_t)npx);
  const double f = (w * 0.5) / tan(CAM_HFOV_DEG * 0.5 * M_PI / 180.0);
  const double cx = w * 0.5, cy = h * 0.5;
  const double th = -CAM_MOUNT_PITCH_DEG * M_PI / 180.0;
  const double sin_th = sin(th), cos_th = cos(th);
  double best_score = 0.0, bx = 0.0, by = 0.0, bw = 0.0, bconf = 0.0;
  static const int dx8[8] = {1, -1, 0, 0, 1, -1, 1, -1};
  static const int dy8[8] = {0, 0, 1, -1, 1, 1, -1, -1};
  for (int sy = 0; sy < rh; ++sy) {
    for (int sx = 0; sx < w; ++sx) {
      int si = sy * w + sx;
      if (ob_seen[si] || ob_dt[si] < 26) continue;
      int sp = 0;
      ob_stack[sp++] = si;
      ob_seen[si] = 1;
      int area = 0, minx = sx, maxx = sx, miny = sy, maxy = sy;
      int maxd = 0;
      while (sp > 0) {
        int i = ob_stack[--sp];
        int y = i / w, x = i - y * w;
        area++;
        if (x < minx) minx = x;
        if (x > maxx) maxx = x;
        if (y < miny) miny = y;
        if (y > maxy) maxy = y;
        if (ob_dt[i] > maxd) maxd = ob_dt[i];
        for (int k = 0; k < 8; ++k) {
          int nx = x + dx8[k], ny = y + dy8[k];
          if (nx < 0 || ny < 0 || nx >= w || ny >= rh) continue;
          int ni = ny * w + nx;
          if (!ob_seen[ni] && ob_dt[ni] >= 26) {
            ob_seen[ni] = 1;
            ob_stack[sp++] = ni;
          }
        }
      }
      if (area < 8 || maxd < 27) continue;
      int X0 = minx - 9, X1 = maxx + 9;
      int Y1 = maxy + 9;
      if (X0 <= 1 || X1 >= w - 2 || Y1 >= rh - 2) continue;
      if (Y1 < 0) continue;
      if (X0 < 0) X0 = 0;
      if (X1 > w - 1) X1 = w - 1;
      int yrow = y0 + Y1;
      if (yrow > h - 1) yrow = h - 1;
      double q = ((double)yrow - cy) / f;
      double denom = sin_th + q * cos_th;
      if (denom <= 1e-4) continue;
      double s_ray = CAM_MOUNT_Z / denom;
      double xr = CAM_MOUNT_X + s_ray * (cos_th - q * sin_th);
      double xcol = 0.5 * (double)(X0 + X1);
      double ym = -((xcol - cx) / f) * s_ray;
      double wm = (double)(X1 - X0) * s_ray / f;
      if (xr <= 0.15 || xr >= 1.30 || fabs(ym) >= 0.55 ||
          wm < 0.12 || wm > 0.35)
        continue;
      double score = (double)area;
      if (score > best_score) {
        best_score = score;
        bx = xr;
        by = ym;
        bw = wm;
        bconf = clampd((double)maxd / 45.0, 0.0, 1.0);
      }
    }
  }
  if (best_score > 0.0) {
    out->obstacle_found = 1;
    out->obstacle_x = bx;
    out->obstacle_y = by;
    out->obstacle_w = bw;
    out->obstacle_conf = bconf;
  }
}

static void analyze_lane(const unsigned char* pixels, int channels, int w, int h,
                         LaneObservation* out) {
  static unsigned char gray[MAX_IMG_PIXELS];
  static unsigned char sm[MAX_IMG_PIXELS];
  static SidePt side_pts[2][MAX_SIDE_PTS];
  static Center centers[MAX_CENTERS];
  static Center kept[MAX_CENTERS];
  int nside[2] = {0, 0};
  memset(out, 0, sizeof(*out));
  const int npix = w * h;
  if (npix > MAX_IMG_PIXELS) return;
  if (channels == 1) {
    memcpy(gray, pixels, (size_t)npix);
  } else {
    for (int i = 0; i < npix; ++i) {
      int r = pixels[3 * i], g = pixels[3 * i + 1], b = pixels[3 * i + 2];
      gray[i] = (unsigned char)((77 * r + 150 * g + 29 * b) >> 8);
    }
  }
  gaussian_blur5(gray, sm, w, h);
  const double f = (w * 0.5) / tan(CAM_HFOV_DEG * 0.5 * M_PI / 180.0);
  const double cx = w * 0.5, cy = h * 0.5;
  int y_top = (int)(cy + 0.055 * h);
  int alt = (int)lround(h * 0.52 * 0.88);
  if (alt > y_top) y_top = alt;
  if (y_top > h - 8) y_top = h - 8;
  int lim = (int)(h * 0.52);
  if (y_top > lim) y_top = lim;
  int y_bot = (int)lround(h * 0.965);
  if (y_bot > h - 1) y_bot = h - 1;
  int lo = (int)(h * 0.95);
  if (lo < y_top + 4) lo = y_top + 4;
  if (y_bot > lo) y_bot = lo;
  const int row_step = 2;
  const int band = (int)(w * 0.035) > 6 ? (int)(w * 0.035) : 6;
  const double half_w = 0.5 * LANE_WIDTH_M;
  const double th = -CAM_MOUNT_PITCH_DEG * M_PI / 180.0;
  const double sin_th = sin(th), cos_th = cos(th);
  int zebra_rows = 0, roi_rows = 0;
  for (int y = y_bot; y >= y_top; y -= row_step) {
    roi_rows++;
    const unsigned char* g = sm + (size_t)y * w;
    double med = median_row(g, w);
    double thr = med - (18.0 > 0.22 * med ? 18.0 : 0.22 * med);
    int runs_a[128], runs_b[128], nruns = 0, dark_count = 0;
    int x = 0;
    while (x < w) {
      if ((double)g[x] < thr) {
        int a = x;
        while (x < w && (double)g[x] < thr) x++;
        int b = x - 1;
        dark_count += b - a + 1;
        if (b - a + 1 >= 2 && nruns < 128) {
          runs_a[nruns] = a; runs_b[nruns] = b; nruns++;
        }
      } else {
        x++;
      }
    }
    double dark_frac = nruns ? (double)dark_count / (double)w : 0.0;
    double q_row = (y - cy) / f;
    double denom_row = sin_th + q_row * cos_th;
    double s_row = denom_row > 1e-4 ? CAM_MOUNT_Z / denom_row : 0.0;
    // A zebra block spans ~half the lane (~0.20-0.22 m projected width),
    // while lane lines are ~0.02-0.03 m.  Classify zebra by physical width
    // instead of raw pixels so distance does not blur the classes.
    int wide_run = 0;
    for (int i = 0; i < nruns; ++i) {
      double wm = (double)(runs_b[i] - runs_a[i] + 1) * s_row / f;
      if (wm >= 0.17) wide_run = 1;
    }
    int is_zebra = ((nruns >= 4 && dark_frac >= 0.10 && dark_frac <= 0.75) ||
                    (nruns >= 2 && wide_run &&
                     dark_frac >= 0.12 && dark_frac <= 0.75));
    if (is_zebra) {
      zebra_rows++;
      continue;
    }
    for (int ri = 0; ri < nruns; ++ri) {
      int a = runs_a[ri], b = runs_b[ri];
      double xc = 0.5 * (a + b);
      {
        double qw = (y - cy) / f;
        double dw = sin_th + qw * cos_th;
        if (dw > 1e-4) {
          double sw = CAM_MOUNT_Z / dw;
          double wm = (double)(b - a + 1) * sw / f;
          if (wm > 0.10) continue;  // obstacle face, not a lane line
        }
      }
      int l0 = a - band < 0 ? 0 : a - band;
      int l1 = a - 2 < 0 ? 0 : a - 2;
      int r0 = b + 3 > w ? w : b + 3;
      int r1 = b + band > w ? w : b + band;
      if (l1 - l0 < 2 || r1 - r0 < 2) continue;
      double lt[64], rt[64];
      int ln = l1 - l0, rn = r1 - r0;
      if (ln > 64) ln = 64;
      if (rn > 64) rn = 64;
      for (int i = 0; i < ln; ++i) lt[i] = g[l0 + i];
      for (int i = 0; i < rn; ++i) rt[i] = g[r0 + i];
      double lb = median_double(lt, ln), rb = median_double(rt, rn);
      double mean_run = 0.0;
      for (int xx = a; xx <= b; ++xx) mean_run += g[xx];
      mean_run /= (double)(b - a + 1);
      double contrast = (lb < rb ? lb : rb) - mean_run;
      if (contrast < 8.0) continue;
      int side = -1;
      if (lb < rb - 2.0) side = 1;
      else if (rb < lb - 2.0) side = 0;
      if (side < 0) continue;
      double q_down = (y - cy) / f;
      double denom = sin_th + q_down * cos_th;
      if (denom <= 1e-4) continue;
      double s_ray = CAM_MOUNT_Z / denom;
      double x_car = CAM_MOUNT_X + s_ray * (cos_th - q_down * sin_th);
      double y_car = -((xc - cx) / f) * s_ray;
      if (x_car >= 0.25 && x_car <= 3.2 && fabs(y_car) < 3.0) {
        int n = nside[side];
        if (n < MAX_SIDE_PTS) {
          side_pts[side][n].x = x_car;
          side_pts[side][n].y = y_car;
          side_pts[side][n].conf = contrast / 35.0 > 1.0 ? 1.0 : contrast / 35.0;
          nside[side] = n + 1;
        }
      }
    }
  }
  int ncent = 0;
  for (int side = 0; side < 2; ++side) {
    int npts = nside[side];
    if (npts < 2) continue;
    for (int i = 0; i < npts; ++i) {
      double px = side_pts[side][i].x, py = side_pts[side][i].y;
      int best_idx[12];
      double best_d2[12];
      int nb = 0;
      for (int j = 0; j < npts; ++j) {
        if (j == i) continue;
        double dx = side_pts[side][j].x - px;
        double dy = side_pts[side][j].y - py;
        double d2 = dx * dx + dy * dy;
        if (d2 <= 1e-8 || d2 > 0.2025) continue;
        if (nb < 12) {
          best_idx[nb] = j; best_d2[nb] = d2; nb++;
        } else {
          int wi = 0;
          for (int t = 1; t < 12; ++t) if (best_d2[t] > best_d2[wi]) wi = t;
          if (d2 < best_d2[wi]) { best_idx[wi] = j; best_d2[wi] = d2; }
        }
      }
      double tx, ty;
      if (nb >= 2) {
        double mx = 0.0, my = 0.0;
        for (int t = 0; t < nb; ++t) {
          mx += side_pts[side][best_idx[t]].x;
          my += side_pts[side][best_idx[t]].y;
        }
        mx /= nb; my /= nb;
        double cxx = 0.0, cyy = 0.0, cxy = 0.0;
        for (int t = 0; t < nb; ++t) {
          double qx = side_pts[side][best_idx[t]].x - mx;
          double qy = side_pts[side][best_idx[t]].y - my;
          cxx += qx * qx; cyy += qy * qy; cxy += qx * qy;
        }
        cxx /= nb; cyy /= nb; cxy /= nb;
        double theta = 0.5 * atan2(2.0 * cxy, cxx - cyy);
        tx = cos(theta); ty = sin(theta);
      } else if (nb == 1) {
        tx = side_pts[side][best_idx[0]].x - px;
        ty = side_pts[side][best_idx[0]].y - py;
        double nrm = hypot(tx, ty);
        if (nrm < 1e-8) continue;
        tx /= nrm; ty /= nrm;
      } else {
        continue;
      }
      if (tx < 0.0 || (fabs(tx) < 1e-4 && ty < 0.0)) { tx = -tx; ty = -ty; }
      if (tx < 0.10) continue;
      double nx, ny;
      if (side == 0) { nx = ty; ny = -tx; }
      else { nx = -ty; ny = tx; }
      double ccx = px + half_w * nx;
      double ccy = py + half_w * ny;
      if (fabs(ccy) > 0.95 || ccx < 0.12 || ccx > 2.2) continue;
      if (ncent < MAX_CENTERS) {
        centers[ncent].x = ccx;
        centers[ncent].y = ccy;
        centers[ncent].conf = side_pts[side][i].conf;
        ncent++;
      }
    }
  }
  if (ncent >= 5) {
    int nk = 0;
    for (int i = 0; i < ncent; ++i) {
      int cnt = 0;
      for (int j = 0; j < ncent; ++j) {
        double dx = centers[j].x - centers[i].x;
        double dy = centers[j].y - centers[i].y;
        double d2 = dx * dx + dy * dy;
        if (d2 > 1e-8 && d2 <= 0.15 * 0.15) cnt++;
      }
      if (cnt >= 2 && nk < MAX_CENTERS) kept[nk++] = centers[i];
    }
    if (nk >= 4) {
      memcpy(centers, kept, sizeof(Center) * (size_t)nk);
      ncent = nk;
    }
  }
  if (ncent > 0) {
    static double rr[MAX_CENTERS];
    double rmin = 1e9, rmax = 0.0;
    int rk = 0;
    for (int i = 0; i < ncent; ++i) {
      rr[i] = hypot(centers[i].x + REAR_OFFSET, centers[i].y);
      if (rr[i] < rmin) { rmin = rr[i]; rk = i; }
      if (rr[i] > rmax) rmax = rr[i];
    }
    const double ld = 0.55;
    if (rmin > ld) {
      out->has_target = 1;
      out->tx = centers[rk].x; out->ty = centers[rk].y;
    } else if (rmax <= ld) {
      double vx[MAX_CENTERS], vy[MAX_CENTERS];
      int m = 0;
      for (int i = 0; i < ncent; ++i)
        if (rr[i] >= rmax - 0.06) { vx[m] = centers[i].x; vy[m] = centers[i].y; m++; }
      if (m > 0) {
        out->has_target = 1;
        out->tx = median_double(vx, m); out->ty = median_double(vy, m);
      }
    } else {
      int near[MAX_CENTERS], m = 0, best = 0;
      double bd = 1e9;
      for (int i = 0; i < ncent; ++i) {
        double d = fabs(rr[i] - ld);
        if (d < bd) { bd = d; best = i; }
        if (d <= 0.05) near[m++] = i;
      }
      if (m == 0) near[m++] = best;
      double vx[MAX_CENTERS], vy[MAX_CENTERS];
      for (int i = 0; i < m; ++i) { vx[i] = centers[near[i]].x; vy[i] = centers[near[i]].y; }
      out->has_target = 1;
      out->tx = median_double(vx, m); out->ty = median_double(vy, m);
    }
    double wsum = 0.0, usum = 0.0;
    for (int i = 0; i < ncent; ++i) {
      double t = centers[i].x > 0.05 ? centers[i].x : 0.05;
      double u = cx - (centers[i].y / t) * f;
      usum += u * centers[i].conf;
      wsum += centers[i].conf;
      out->rx[i] = centers[i].x;
      out->ry[i] = centers[i].y;
    }
    out->nraw = ncent;
    out->rows_used = ncent;
    if (wsum > 0.0) {
      out->cx = usum / wsum;
      out->err = (out->cx - cx) / cx;
    }
  }
  out->finish_score = (double)zebra_rows / (double)(roi_rows > 0 ? roi_rows : 1);
  detect_obstacle_dt(sm, w, h, out);
}

typedef struct { double x, y; } Pt;
typedef struct { int ok; double cx, cy, r, rms; int cnt; } CircleFit;
typedef struct { int ok; double px, py, tx, ty, rms; int cnt; } LineFit;
typedef struct {
  double kappa, he, e, tx, ty, px, py;
} LocalState;

static uint32_t g_rng = 2025u;
static uint32_t rng_next(void) {
  g_rng ^= g_rng << 13;
  g_rng ^= g_rng >> 17;
  g_rng ^= g_rng << 5;
  return g_rng;
}
static int rng_index(int n) { return (int)(rng_next() % (uint32_t)n); }

static inline int in_ring(double x, double y, double cx, double cy,
                          double R, double tol) {
  double dx = x - cx, dy = y - cy;
  double d2 = dx * dx + dy * dy;
  double lo = R - tol, hi = R + tol;
  return d2 > lo * lo && d2 < hi * hi;
}

static int circle_three(const Pt* p1, const Pt* p2, const Pt* p3,
                        double* cx, double* cy, double* r) {
  double ax = p1->x, ay = p1->y, bx = p2->x, by = p2->y;
  double cx3 = p3->x, cy3 = p3->y;
  double d = 2.0 * (ax * (by - cy3) + bx * (cy3 - ay) + cx3 * (ay - by));
  if (fabs(d) < 1e-8) return 0;
  double a2 = ax * ax + ay * ay, b2 = bx * bx + by * by;
  double c2 = cx3 * cx3 + cy3 * cy3;
  double ux = (a2 * (by - cy3) + b2 * (cy3 - ay) + c2 * (ay - by)) / d;
  double uy = (a2 * (cx3 - bx) + b2 * (ax - cx3) + c2 * (bx - ax)) / d;
  *cx = ux; *cy = uy; *r = hypot(ax - ux, ay - uy);
  return 1;
}

static int solve3(double A[3][3], double b[3], double x[3]) {
  for (int col = 0; col < 3; ++col) {
    int piv = col;
    for (int r = col + 1; r < 3; ++r)
      if (fabs(A[r][col]) > fabs(A[piv][col])) piv = r;
    if (fabs(A[piv][col]) < 1e-14) return 0;
    if (piv != col) {
      for (int c = 0; c < 3; ++c) { double t = A[col][c]; A[col][c] = A[piv][c]; A[piv][c] = t; }
      double t = b[col]; b[col] = b[piv]; b[piv] = t;
    }
    double div = A[col][col];
    for (int c = col; c < 3; ++c) A[col][c] /= div;
    b[col] /= div;
    for (int r = 0; r < 3; ++r) {
      if (r == col) continue;
      double fac = A[r][col];
      for (int c = col; c < 3; ++c) A[r][c] -= fac * A[col][c];
      b[r] -= fac * b[col];
    }
  }
  for (int i = 0; i < 3; ++i) x[i] = b[i];
  return 1;
}

static int fit_circle_ls(const Pt* lp, int n, double* cx, double* cy,
                         double* r, double* rms) {
  if (n < 3) return 0;
  double A[3][3] = {{0}}, b[3] = {0};
  for (int i = 0; i < n; ++i) {
    double x = lp[i].x, y = lp[i].y, s = x * x + y * y;
    A[0][0] += x * x; A[0][1] += x * y; A[0][2] += x;
    A[1][1] += y * y; A[1][2] += y; A[2][2] += 1.0;
    b[0] -= x * s; b[1] -= y * s; b[2] -= s;
  }
  A[1][0] = A[0][1]; A[2][0] = A[0][2]; A[2][1] = A[1][2];
  double sol[3];
  if (!solve3(A, b, sol)) return 0;
  double Cx = -sol[0] / 2.0, Cy = -sol[1] / 2.0;
  double r2 = Cx * Cx + Cy * Cy - sol[2];
  if (r2 <= 1e-5) return 0;
  double R = sqrt(r2), sse = 0.0;
  for (int i = 0; i < n; ++i) {
    double d = hypot(lp[i].x - Cx, lp[i].y - Cy) - R;
    sse += d * d;
  }
  *cx = Cx; *cy = Cy; *r = R; *rms = sqrt(sse / n);
  return 1;
}

static int pca_line(const Pt* lp, int n, double* px, double* py,
                    double* tx, double* ty, double* rms) {
  if (n < 2) return 0;
  double mx = 0.0, my = 0.0;
  for (int i = 0; i < n; ++i) { mx += lp[i].x; my += lp[i].y; }
  mx /= n; my /= n;
  double cxx = 0.0, cyy = 0.0, cxy = 0.0;
  for (int i = 0; i < n; ++i) {
    double qx = lp[i].x - mx, qy = lp[i].y - my;
    cxx += qx * qx; cyy += qy * qy; cxy += qx * qy;
  }
  double theta = 0.5 * atan2(2.0 * cxy, cxx - cyy);
  double T0 = cos(theta), T1 = sin(theta);
  if (T0 < 0.0) { T0 = -T0; T1 = -T1; }
  double n0 = -T1, n1 = T0, sse = 0.0;
  for (int i = 0; i < n; ++i) {
    double d = (lp[i].x - mx) * n0 + (lp[i].y - my) * n1;
    sse += d * d;
  }
  *px = mx; *py = my; *tx = T0; *ty = T1; *rms = sqrt(sse / n);
  return 1;
}

static CircleFit ransac_circle(const Pt* lp, int n, double tol, int iters) {
  CircleFit res;
  memset(&res, 0, sizeof(res));
  res.rms = 9.0;
  if (n < 4) return res;
  g_rng = 2025u;
  int best_cnt = 0;
  double bCx = 0.0, bCy = 0.0, bR = 0.0;
  for (int it = 0; it < iters; ++it) {
    int i = rng_index(n), j = rng_index(n), k = rng_index(n);
    if (i == j || i == k || j == k) continue;
    double Cx, Cy, R;
    if (!circle_three(&lp[i], &lp[j], &lp[k], &Cx, &Cy, &R)) continue;
    if (R < 0.28 || R > 2.8) continue;
    int cnt = 0;
    for (int t = 0; t < n; ++t) {
      if (in_ring(lp[t].x, lp[t].y, Cx, Cy, R, tol)) cnt++;
    }
    if (cnt > best_cnt) { best_cnt = cnt; bCx = Cx; bCy = Cy; bR = R; }
  }
  if (best_cnt < 4) return res;
  Pt inl[512];
  int ninl = 0;
  for (int t = 0; t < n && t < 512; ++t) {
    if (in_ring(lp[t].x, lp[t].y, bCx, bCy, bR, tol)) inl[ninl++] = lp[t];
  }
  double Cx = bCx, Cy = bCy, R = bR, rms = 9.0;
  for (int rep = 0; rep < 2; ++rep) {
    if (ninl < 4) break;
    double nx, ny, nr, nrms;
    if (!fit_circle_ls(inl, ninl, &nx, &ny, &nr, &nrms)) break;
    Cx = nx; Cy = ny; R = nr; rms = nrms;
    int m2 = 0;
    for (int t = 0; t < n && t < 512; ++t) {
      if (in_ring(lp[t].x, lp[t].y, Cx, Cy, R, tol)) inl[m2++] = lp[t];
    }
    ninl = m2;
  }
  if (ninl < 4) return res;
  if (!fit_circle_ls(inl, ninl, &Cx, &Cy, &R, &rms)) return res;
  if (R < 0.28 || R > 2.8) return res;
  res.ok = 1; res.cx = Cx; res.cy = Cy; res.r = R; res.rms = rms;
  res.cnt = ninl;
  return res;
}

static LineFit ransac_line(const Pt* lp, int n, double tol, int iters) {
  LineFit res;
  memset(&res, 0, sizeof(res));
  res.rms = 9.0;
  if (n < 2) return res;
  g_rng = 2025u;
  int best_cnt = 0;
  double bpx = 0.0, bpy = 0.0, bdx = 1.0, bdy = 0.0;
  for (int it = 0; it < iters; ++it) {
    int i = rng_index(n), j = rng_index(n);
    if (i == j) continue;
    double dx = lp[j].x - lp[i].x, dy = lp[j].y - lp[i].y;
    double nr = hypot(dx, dy);
    if (nr < 0.03) continue;
    dx /= nr; dy /= nr;
    double nx = -dy, ny = dx;
    int cnt = 0;
    for (int t = 0; t < n; ++t) {
      double d = fabs((lp[t].x - lp[i].x) * nx + (lp[t].y - lp[i].y) * ny);
      if (d < tol) cnt++;
    }
    if (cnt > best_cnt) {
      best_cnt = cnt; bpx = lp[i].x; bpy = lp[i].y; bdx = dx; bdy = dy;
    }
  }
  if (best_cnt < 3) return res;
  double nx = -bdy, ny = bdx;
  Pt inl[512];
  int ninl = 0;
  for (int t = 0; t < n && t < 512; ++t) {
    double d = fabs((lp[t].x - bpx) * nx + (lp[t].y - bpy) * ny);
    if (d < tol) inl[ninl++] = lp[t];
  }
  if (ninl < 2) return res;
  double px, py, tx, ty, rms;
  if (!pca_line(inl, ninl, &px, &py, &tx, &ty, &rms)) return res;
  res.ok = 1; res.px = px; res.py = py; res.tx = tx; res.ty = ty;
  res.rms = rms; res.cnt = ninl;
  return res;
}

typedef struct { int gx, gy; double sx, sy; int cnt; } GridCell;
static int cmp_cell(const void* a, const void* b) {
  const GridCell* ca = (const GridCell*)a;
  const GridCell* cb = (const GridCell*)b;
  if (ca->gx != cb->gx) return ca->gx < cb->gx ? -1 : 1;
  if (ca->gy != cb->gy) return ca->gy < cb->gy ? -1 : 1;
  return 0;
}

typedef struct {
  int n;
  Pt pts[MAP_MAX];
} PathMap;

static void map_clean(PathMap* m) {
  static GridCell cells[MAP_MAX];
  int n = 0;
  for (int i = 0; i < m->n; ++i) {
    Pt p = m->pts[i];
    if (p.x > MAP_X_MIN && p.x < MAP_X_MAX && fabs(p.y) < MAP_Y_MAX) {
      m->pts[n++] = p;
    }
  }
  m->n = n;
  if (n == 0) return;
  for (int i = 0; i < n; ++i) {
    cells[i].gx = (int)lround(m->pts[i].x / MAP_GRID_M);
    cells[i].gy = (int)lround(m->pts[i].y / MAP_GRID_M);
    cells[i].sx = m->pts[i].x;
    cells[i].sy = m->pts[i].y;
    cells[i].cnt = 1;
  }
  qsort(cells, (size_t)n, sizeof(GridCell), cmp_cell);
  int out = 0;
  for (int i = 0; i < n; ) {
    int j = i + 1;
    double sx = cells[i].sx, sy = cells[i].sy;
    int cnt = 1;
    while (j < n && cells[j].gx == cells[i].gx && cells[j].gy == cells[i].gy) {
      sx += cells[j].sx; sy += cells[j].sy; cnt++; j++;
    }
    m->pts[out].x = sx / cnt;
    m->pts[out].y = sy / cnt;
    out++;
    i = j;
  }
  m->n = out;
}

static void map_advance(PathMap* m, double ds, double dpsi) {
  if (m->n > 0) {
    double cp = cos(-dpsi), sp = sin(-dpsi);
    for (int i = 0; i < m->n; ++i) {
      double px = m->pts[i].x - ds;
      double py = m->pts[i].y;
      m->pts[i].x = cp * px - sp * py;
      m->pts[i].y = sp * px + cp * py;
    }
  }
  map_clean(m);
}

static void map_add_observations(PathMap* m, const LaneObservation* obs) {
  if (obs->nraw <= 0) return;
  static double nx[MAX_CENTERS], ny[MAX_CENTERS];
  int nn = obs->nraw < MAX_CENTERS ? obs->nraw : MAX_CENTERS;
  for (int i = 0; i < nn; ++i) {
    nx[i] = obs->rx[i] + REAR_OFFSET;
    ny[i] = obs->ry[i];
  }
  if (m->n >= 12 && nn >= 4) {
    double vecx[MAX_CENTERS];
    int ngood = 0;
    for (int i = 0; i < nn; ++i) {
      double best = 1e9, bx = 0.0, by = 0.0;
      for (int j = 0; j < m->n; ++j) {
        double dx = nx[i] - m->pts[j].x, dy = ny[i] - m->pts[j].y;
        double d2 = dx * dx + dy * dy;
        if (d2 < best) { best = d2; bx = dx; by = dy; }
      }
      if (best < 0.35 * 0.35 && fabs(by) < 0.22) {
        vecx[ngood++] = bx;
      }
    }
    if (ngood >= 3) {
      double corr = median_double(vecx, ngood);
      corr = clampd(corr, -0.03, 0.03);
      for (int j = 0; j < m->n; ++j) m->pts[j].x += corr;
    }
  }
  for (int i = 0; i < nn && m->n < MAP_MAX; ++i) {
    m->pts[m->n].x = nx[i];
    m->pts[m->n].y = ny[i];
    m->n++;
  }
  map_clean(m);
}

static int fit_local_state(const PathMap* m, double win, LocalState* st) {
  Pt lp[512];
  int n = 0;
  for (int i = 0; i < m->n; ++i) {
    if (m->pts[i].x * m->pts[i].x + m->pts[i].y * m->pts[i].y
        <= win * win) {
      if (n < 512) lp[n++] = m->pts[i];
    }
  }
  if (n < 6) return 0;
  CircleFit cf = ransac_circle(lp, n, 0.03, 40);
  LineFit lf = ransac_line(lp, n, 0.025, 30);
  int ccnt = cf.ok ? cf.cnt : 0;
  int lcnt = lf.ok ? lf.cnt : 0;
  double line_rms = lf.ok ? lf.rms : 9.0;
  int need_cnt = (int)(0.42 * n);
  if (need_cnt < 7) need_cnt = 7;
  int use_circle = (cf.ok && cf.rms <= 0.035 &&
                    cf.r >= 0.28 && cf.r <= 1.8 &&
                    ccnt >= need_cnt &&
                    (double)ccnt >= 0.9 * (double)(lcnt > 1 ? lcnt : 1) &&
                    cf.rms <= (0.015 > 0.9 * line_rms ? 0.015 : 0.9 * line_rms));
  if (use_circle) {
    double d0 = hypot(cf.cx, cf.cy);
    if (d0 < 1e-6) return 0;
    double rvx = -cf.cx / d0, rvy = -cf.cy / d0;
    double ppx = cf.cx + cf.r * rvx, ppy = cf.cy + cf.r * rvy;
    double tx = -rvy, ty = rvx;
    if (tx < 0.0) { tx = -tx; ty = -ty; }
    if (tx < 0.1) return 0;
    double nx = -ty, ny = tx;
    double ksign = ((cf.cx - ppx) * nx + (cf.cy - ppy) * ny) > 0.0 ? 1.0 : -1.0;
    double e = (-ppx) * nx + (-ppy) * ny;
    st->kappa = ksign / cf.r;
    st->he = atan2(ty, tx);
    st->e = e; st->tx = tx; st->ty = ty; st->px = ppx; st->py = ppy;
    return 1;
  }
  if (lf.ok) {
    double tx = lf.tx, ty = lf.ty;
    if (tx < 0.0) { tx = -tx; ty = -ty; }
    if (tx < 0.1) { tx = 1.0; ty = 0.0; }
    double nx = -ty, ny = tx;
    double dot = lf.px * nx + lf.py * ny;
    double fx = lf.px - nx * dot, fy = lf.py - ny * dot;
    double e = (-fx) * nx + (-fy) * ny;
    st->kappa = 0.0;
    st->he = atan2(ty, tx);
    st->e = e; st->tx = tx; st->ty = ty; st->px = fx; st->py = fy;
    return 1;
  }
  return 0;
}

static double curvature_near(const PathMap* m, double tx, double ty,
                             double radius) {
  if (m->n < 6) return 0.0;
  int k = -1;
  double best2 = 1e30;
  for (int i = 0; i < m->n; ++i) {
    double dx = m->pts[i].x - tx, dy = m->pts[i].y - ty;
    double d2 = dx * dx + dy * dy;
    if (d2 < best2) { best2 = d2; k = i; }
  }
  if (k < 0 || best2 > 0.22 * 0.22) return 0.0;
  Pt lp[512];
  int n = 0;
  double r2 = radius * radius;
  for (int i = 0; i < m->n; ++i) {
    double dx = m->pts[i].x - m->pts[k].x;
    double dy = m->pts[i].y - m->pts[k].y;
    if (dx * dx + dy * dy <= r2) {
      if (n < 512) lp[n++] = m->pts[i];
    }
  }
  if (n < 5) return 0.0;
  CircleFit cf = ransac_circle(lp, n, 0.03, 24);
  if (!cf.ok) return 0.0;
  if (cf.r < 0.25 || cf.r > 3.0 || cf.rms > 0.025 || cf.cnt < 5) return 0.0;
  return 1.0 / cf.r;
}

typedef struct {
  double speed, max_servo, a_lat, a_brake, corner_min;
  double k_head, k_lat, k_yaw, steer_alpha, preview, warmup_speed;
  double filt_tgt, last_servo, last_kappa, last_he, last_e;
  int has_filt, has_servo;
  /* Route-mode LQR / adaptive-fusion state. */
  double steer_est, last_delta_cmd, avoid_offset;
  double cam_e, cam_he, cam_kappa;
  int has_cam, mismatch_frames, agree_frames, adaptive;
  double ob_x, ob_y, ob_w;
  int ob_has, ob_miss, ob_hits;
} LapController;

typedef struct {
  double e_route, he_route, e_cam, he_cam, e_fused, he_fused;
  double kappa, kappa_cam, e_diff, he_diff;
  double avoid_offset, obstacle_x, obstacle_y, obstacle_w;
  double steer_est_deg, delta_ff_deg, u_cmd_deg;
  int cam_ok, adaptive, obstacle_found, obstacle_active;
} RouteDebug;

static void ctrl_init(LapController* c, double speed, double max_servo,
                      double a_lat, double k_head, double k_lat) {
  memset(c, 0, sizeof(*c));
  c->speed = speed;
  c->max_servo = max_servo < STEERING_LIMIT_RAD * SERVO_DEG_PER_RAD
                     ? max_servo : STEERING_LIMIT_RAD * SERVO_DEG_PER_RAD;
  c->a_lat = a_lat;
  c->a_brake = 2.5;
  c->corner_min = 0.35;
  c->k_head = k_head;
  c->k_lat = k_lat;
  c->k_yaw = 0.08;
  c->steer_alpha = 0.70;
  c->preview = 0.06;
  c->warmup_speed = 0.8;
}

static void ctrl_control(LapController* c, const LaneObservation* obs,
                         const PathMap* map, double speed_est, double yaw_rate,
                         double* servo_out, double* v_out,
                         const char** mode_out) {
  double delta = c->last_servo / SERVO_DEG_PER_RAD;
  const char* mode = "warmup";
  LocalState st;
  double near2 = 1e30;
  for (int i = 0; i < map->n; ++i) {
    double d2 = map->pts[i].x * map->pts[i].x
                + map->pts[i].y * map->pts[i].y;
    if (d2 < near2) near2 = d2;
  }
  if (fit_local_state(map, 0.75, &st) && near2 < 0.35 * 0.35) {
    mode = "map";
    double kappa = st.kappa, he = st.he, e = st.e;
    double tx = st.tx, ty = st.ty, ppx = st.px, ppy = st.py;
    if (fabs(kappa) < 0.05 && fabs(c->last_kappa) >= 0.30) {
      int curve_ahead = (obs->nraw == 0) ||
                        (obs->has_target && fabs(obs->ty) > 0.14);
      if (curve_ahead) {
        kappa = c->last_kappa;
        he = 0.7 * c->last_he;
        e = 0.7 * c->last_e;
      } else {
        c->last_kappa = 0.0;
      }
    }
    if (fabs(kappa) >= 0.05) {
      c->last_kappa = kappa;
      c->last_he = he;
      c->last_e = e;
    }
    double pv = c->preview * (0.6 + fabs(speed_est));
    double k_preview = curvature_near(map, ppx + tx * pv, ppy + ty * pv, 0.30);
    if (fabs(kappa) > 0.05 && k_preview > 0.0)
      k_preview *= (kappa >= 0.0 ? 1.0 : -1.0);
    delta = atan(WHEELBASE_M * kappa) + c->k_head * he
            - atan(c->k_lat * e / (fabs(speed_est) + 0.35));
    double yaw_corr = -c->k_yaw * (yaw_rate - speed_est * kappa);
    delta += clampd(yaw_corr, -0.12, 0.12);
    double k_cmd = fabs(tan(clampd(delta, -STEERING_LIMIT_RAD,
                                   STEERING_LIMIT_RAD))) / WHEELBASE_M;
    double k_ahead = fabs(kappa);
    if (fabs(k_preview) > k_ahead) k_ahead = fabs(k_preview);
    if (k_cmd > k_ahead) k_ahead = k_cmd;
    if (k_ahead < 0.06) k_ahead = 0.06;
    double v_des = c->speed;
    double v_curve = sqrt(c->a_lat / k_ahead);
    if (v_curve < v_des) v_des = v_curve;
    static const double looks[5] = {0.15, 0.35, 0.60, 0.90, 1.25};
    for (int li = 0; li < 5; ++li) {
      double look = looks[li];
      double kk = curvature_near(map, ppx + tx * look, ppy + ty * look, 0.32);
      if (kk > 0.05) {
        double vc = sqrt(c->a_lat / kk);
        if (vc < c->corner_min) vc = c->corner_min;
        double v_allow = sqrt(vc * vc + 2.0 * c->a_brake * look);
        if (v_allow < v_des) v_des = v_allow;
      }
    }
    if (v_des < c->corner_min) v_des = c->corner_min;
    *v_out = v_des;
  } else {
    if (obs->has_target) {
      double xt = obs->tx, yt = obs->ty;
      double tdist = hypot(xt + REAR_OFFSET, yt);
      if (tdist <= 1.35 * 0.55) {
        if (!c->has_filt) { c->filt_tgt = yt; c->has_filt = 1; }
        c->filt_tgt = 0.75 * yt + 0.25 * c->filt_tgt;
        double xr = xt + REAR_OFFSET;
        delta = atan2(2.0 * WHEELBASE_M * c->filt_tgt,
                      xr * xr + c->filt_tgt * c->filt_tgt);
      }
    }
    double kcmd = fabs(tan(clampd(delta, -STEERING_LIMIT_RAD,
                                  STEERING_LIMIT_RAD))) / WHEELBASE_M;
    double max_k = kcmd > 0.08 ? kcmd : 0.08;
    double v = sqrt((c->a_lat > 0.8 ? c->a_lat : 0.8) / max_k);
    if (c->warmup_speed < v) v = c->warmup_speed;
    if (c->speed < v) v = c->speed;
    if (v < c->corner_min) v = c->corner_min;
    *v_out = v;
  }
  double servo_raw = clampd(delta * SERVO_DEG_PER_RAD,
                            -c->max_servo, c->max_servo);
  double servo_cmd;
  if (c->has_servo) {
    servo_cmd = c->steer_alpha * servo_raw
                + (1.0 - c->steer_alpha) * c->last_servo;
  } else {
    servo_cmd = servo_raw;
    c->has_servo = 1;
  }
  c->last_servo = servo_cmd;
  *servo_out = servo_cmd;
  *mode_out = mode;
}

typedef struct {
  double v_left, v_right, v;
  uint64_t last_capture_ns, last_imu_ts;
  double last_gz, last_steer_rad;
  int have_gz, have_capture, have_imu_ts;
} Odometry;

typedef struct {
  int idx;
  double x, y, yaw;
  double length, step, last_s, progress;
} RouteState;

typedef struct {
  double s, px, py, dist;
} RouteProj;

static double g_route_len = 0.0, g_route_step = 0.03;
static double g_obstacle_route_s = -1.0;

static double wrap_pi(double a) {
  while (a > M_PI) a -= 2.0 * M_PI;
  while (a < -M_PI) a += 2.0 * M_PI;
  return a;
}

static double route_total_length(void) {
  int n = FOGSIM_ROUTE_N;
  double total = 0.0;
  for (int i = 0; i < n; ++i) {
    int j = (i + 1) % n;
    double dx = (double)FOGSIM_ROUTE_X[j] - FOGSIM_ROUTE_X[i];
    double dy = (double)FOGSIM_ROUTE_Y[j] - FOGSIM_ROUTE_Y[i];
    total += hypot(dx, dy);
  }
  return total;
}

static void route_init(RouteState* r) {
  r->idx = 0;
  r->x = FOGSIM_ROUTE_X[0];
  r->y = FOGSIM_ROUTE_Y[0];
  /* Matches world.json start yaw: west along the bottom straight. */
  r->yaw = M_PI;
  r->length = route_total_length();
  r->step = r->length / (double)FOGSIM_ROUTE_N;
  r->last_s = 0.0;
  r->progress = 0.0;
  g_route_len = r->length;
  g_route_step = r->step;
  // Arc position of the nominal box obstacle (world.json 5.742, 3.635) used
  // to slow down in the tight corridor even if camera detection flickers.
  double best = 1e9;
  for (int i = 0; i < FOGSIM_ROUTE_N; ++i) {
    double dx = (double)FOGSIM_ROUTE_X[i] - 5.742;
    double dy = (double)FOGSIM_ROUTE_Y[i] - 3.635;
    double d2 = dx * dx + dy * dy;
    if (d2 < best) { best = d2; g_obstacle_route_s = (double)i * r->step; }
  }
}

static void route_update_pose(RouteState* r, double ds, double dpsi) {
  double yaw_mid = r->yaw + 0.5 * dpsi;
  r->x += ds * cos(yaw_mid);
  r->y += ds * sin(yaw_mid);
  r->yaw = wrap_pi(r->yaw + dpsi);
}

static void route_interp(double s, double* px, double* py) {
  double len = g_route_len, step = g_route_step;
  s = fmod(s, len);
  if (s < 0.0) s += len;
  double f = s / step;
  int i = (int)floor(f) % FOGSIM_ROUTE_N;
  if (i < 0) i += FOGSIM_ROUTE_N;
  int j = (i + 1) % FOGSIM_ROUTE_N;
  double t = f - floor(f);
  *px = (double)FOGSIM_ROUTE_X[i] * (1.0 - t)
        + (double)FOGSIM_ROUTE_X[j] * t;
  *py = (double)FOGSIM_ROUTE_Y[i] * (1.0 - t)
        + (double)FOGSIM_ROUTE_Y[j] * t;
}

static void route_tangent(double s, double h, double* tx, double* ty) {
  double ax, ay, bx, by;
  route_interp(s - h, &ax, &ay);
  route_interp(s + h, &bx, &by);
  double dx = bx - ax, dy = by - ay;
  double nr = hypot(dx, dy);
  if (nr < 1e-9) { *tx = 1.0; *ty = 0.0; return; }
  *tx = dx / nr; *ty = dy / nr;
}

static double route_curvature(double s, double h) {
  double x0, y0, x1, y1, x2, y2;
  route_interp(s - h, &x0, &y0);
  route_interp(s, &x1, &y1);
  route_interp(s + h, &x2, &y2);
  double v1x = x1 - x0, v1y = y1 - y0;
  double v2x = x2 - x1, v2y = y2 - y1;
  double cross = v1x * v2y - v1y * v2x;
  double den = hypot(v1x, v1y) * hypot(v2x, v2y) * hypot(x2 - x0, y2 - y0);
  if (den < 1e-9) return 0.0;
  return 2.0 * cross / den;
}

static void route_project(RouteState* r, RouteProj* pr) {
  int n = FOGSIM_ROUTE_N;
  double best = 1e30, bt = 0.0, bpx = 0.0, bpy = 0.0;
  int bi = r->idx;
  /* Local window around the current index (-0.45 m .. +1.05 m of arc).  The
   * route self-intersects at the two roundabout tangencies and at the
   * bottom-middle X crossing, but the crossing strands are >100 samples
   * (>3 m of arc) apart in index order, so this window never locks onto the
   * other strand while driving through a self-intersection. */
  for (int off = -15; off <= 35; ++off) {
    int i = (r->idx + off) % n;
    if (i < 0) i += n;
    int j = (i + 1) % n;
    double ax = FOGSIM_ROUTE_X[i], ay = FOGSIM_ROUTE_Y[i];
    double bx = FOGSIM_ROUTE_X[j], by = FOGSIM_ROUTE_Y[j];
    double dx = bx - ax, dy = by - ay;
    double l2 = dx * dx + dy * dy;
    double t = l2 > 1e-12 ? ((r->x - ax) * dx + (r->y - ay) * dy) / l2 : 0.0;
    t = clampd(t, 0.0, 1.0);
    double px = ax + dx * t, py = ay + dy * t;
    double d2 = (px - r->x) * (px - r->x) + (py - r->y) * (py - r->y);
    if (d2 < best) {
      best = d2; bi = i; bt = t; bpx = px; bpy = py;
    }
  }
  r->idx = bi;
  double s = ((double)bi + bt) * r->step;
  double delta = s - r->last_s;
  if (delta < -0.5 * r->length) delta += r->length;
  else if (delta > 0.5 * r->length) delta -= r->length;
  r->progress += delta;
  r->last_s = s;
  pr->s = s; pr->px = bpx; pr->py = bpy; pr->dist = sqrt(best);
}

/* Gain-scheduled discrete LQR for the Frenet error model
 *
 *   x = [e_lat, e_heading, u_steer],  u_steer = delta - atan(L*kappa_ref)
 *   e_lat'     = -v * e_heading
 *   e_heading' = -(v/L) * u_steer
 *   u_steer'   = (u_cmd - u_steer) / tau_act
 *
 * with Q=diag(25,4,0.3), R=4.1, dt=0.02 s, tau_act=0.045 s.  The gains are
 * precomputed from the discrete Riccati equation and interpolated by speed.
 * R is large enough that the state-feedback perturbation stays well below
 * the servo/rate limits on the tight R50/roundabout transitions.
 */
static void route_lqr_gains(double v, double k[3]) {
  static const double tbl[][4] = {
      {0.2, 2.3994, -1.2788, 0.1083},
      {0.4, 2.3568, -1.2854, 0.1881},
      {0.6, 2.3161, -1.2914, 0.2652},
      {0.8, 2.2772, -1.2971, 0.3398},
      {1.0, 2.2398, -1.3023, 0.4121},
      {1.2, 2.2038, -1.3072, 0.4824},
      {1.4, 2.1692, -1.3117, 0.5507},
      {1.6, 2.1358, -1.3159, 0.6173},
      {1.8, 2.1035, -1.3199, 0.6823},
      {2.0, 2.0722, -1.3235, 0.7457},
      {2.2, 2.0419, -1.3269, 0.8076},
      {2.4, 2.0125, -1.3301, 0.8682},
      {2.6, 1.9840, -1.3330, 0.9275},
  };
  const int n = (int)(sizeof(tbl) / sizeof(tbl[0]));
  v = clampd(v, tbl[0][0], tbl[n - 1][0]);
  int i = 0;
  while (i + 1 < n && v > tbl[i + 1][0]) i++;
  double t = (v - tbl[i][0]) / (tbl[i + 1][0] - tbl[i][0]);
  t = clampd(t, 0.0, 1.0);
  for (int j = 0; j < 3; ++j)
    k[j] = tbl[i][j + 1] * (1.0 - t) + tbl[i + 1][j + 1] * t;
}

static void route_point_car(const RouteState* r, double ahead_s,
                            double* lx, double* ly) {
  double wx, wy;
  route_interp(r->progress + ahead_s, &wx, &wy);
  double dx = wx - r->x, dy = wy - r->y;
  double cp = cos(r->yaw), sp = sin(r->yaw);
  *lx = cp * dx + sp * dy;
  *ly = -sp * dx + cp * dy;
}

static double route_s_dist(double a, double b) {
  double d = fabs(a - b);
  if (d > 0.5 * g_route_len) d = g_route_len - d;
  return d;
}

static void route_control(RouteState* r, const RouteProj* pr,
                          const PathMap* map, const LaneObservation* obs,
                          LapController* c, double speed_est, double dt,
                          double* servo_out, double* v_out,
                          const char** mode_out, RouteDebug* dbg) {
  memset(dbg, 0, sizeof(*dbg));
  double s = r->progress;
  double k_prev = 0.05 + 0.05 * clampd(speed_est, 0.4, 2.4);
  double kappa_route = route_curvature(s + k_prev, ROUTE_CURV_H);
  double tx, ty;
  route_tangent(s + 0.02, 0.14, &tx, &ty);
  double he_route = wrap_pi(atan2(ty, tx) - r->yaw);
  double dx = pr->px - r->x, dy = pr->py - r->y;
  double cp = cos(r->yaw), sp = sin(r->yaw);
  double ly = -sp * dx + cp * dy;
  double e_route = -ly;

  /* --- Camera local path observation (PathMap -> RANSAC circle/line). --- */
  int cam_ok = 0;
  double cam_e = 0.0, cam_he = 0.0, cam_kappa = 0.0;
  if (map->n >= 6) {
    double near2 = 1e30;
    for (int i = 0; i < map->n; ++i) {
      double d2 = map->pts[i].x * map->pts[i].x
                  + map->pts[i].y * map->pts[i].y;
      if (d2 < near2) near2 = d2;
    }
    LocalState st;
    if (near2 < 0.35 * 0.35 && fit_local_state(map, 0.75, &st) &&
        fabs(st.e) < 0.60 && fabs(st.he) < 1.2 && fabs(st.kappa) < 3.5) {
      if (!c->has_cam) {
        c->cam_e = st.e;
        c->cam_he = st.he;
        c->cam_kappa = st.kappa;
        c->has_cam = 1;
      } else {
        c->cam_e = 0.65 * c->cam_e + 0.35 * st.e;
        c->cam_he = 0.65 * c->cam_he + 0.35 * st.he;
        c->cam_kappa = 0.75 * c->cam_kappa + 0.25 * st.kappa;
      }
      cam_ok = 1;
      cam_e = c->cam_e;
      cam_he = c->cam_he;
      cam_kappa = c->cam_kappa;
    } else {
      c->has_cam = 0;
    }
  } else {
    c->has_cam = 0;
  }

  /* --- Map-change monitor: persistent camera/route disagreement switches
   *     the controller from map-guided to camera-local path following. --- */
  double e_diff = cam_ok ? cam_e - e_route : 0.0;
  double he_diff = cam_ok ? cam_he - he_route : 0.0;
  if (cam_ok) {
    // Curvature makes the local-map heading a lagged prediction, so only the
    // lateral offset residual is used for persistent map-change detection.
    if (fabs(e_diff) > 0.22) c->mismatch_frames++;
    else if (c->mismatch_frames > 0) c->mismatch_frames--;
    if (c->mismatch_frames >= 80) c->adaptive = 1;
    if (c->adaptive) {
      if (fabs(e_diff) < 0.10) c->agree_frames++;
      else c->agree_frames = 0;
      if (c->agree_frames >= 80) c->adaptive = 0;
    } else {
      c->agree_frames = 0;
    }
  } else {
    if (c->mismatch_frames > 0) c->mismatch_frames--;
    c->agree_frames = 0;
  }
  double w_cam = 0.0;
  if (cam_ok) {
    if (c->adaptive) w_cam = 0.85;
    else if (fabs(e_diff) < 0.05 && fabs(he_diff) < 0.45) w_cam = 0.10;
  }
  double e_f = (1.0 - w_cam) * e_route + w_cam * cam_e;
  double he_f = (1.0 - w_cam) * he_route + w_cam * cam_he;
  double kappa_f = kappa_route;
  if (c->adaptive && cam_ok)
    kappa_f = 0.20 * kappa_route + 0.80 * cam_kappa;

  /* --- Camera obstacle detection: lateral clearance offset (reference path
   *     shift, left positive) and speed reduction. --- */
  int obstacle_active = 0;
  double avoid_target = 0.0;
  if (obs && obs->obstacle_found) {
    int jump = c->ob_has &&
               (fabs(obs->obstacle_x - c->ob_x) > 0.55 ||
                fabs(obs->obstacle_y - c->ob_y) > 0.30);
    if (!c->ob_has || jump) {
      c->ob_x = obs->obstacle_x;
      c->ob_y = obs->obstacle_y;
      c->ob_w = obs->obstacle_w;
      c->ob_has = 1;
      c->ob_hits = 1;
    } else {
      c->ob_x = 0.70 * c->ob_x + 0.30 * obs->obstacle_x;
      c->ob_y = 0.70 * c->ob_y + 0.30 * obs->obstacle_y;
      c->ob_w = 0.70 * c->ob_w + 0.30 * obs->obstacle_w;
      if (c->ob_hits < 1000) c->ob_hits++;
    }
    c->ob_miss = 0;
  } else if (c->ob_has) {
    if (++c->ob_miss > 8) {
      c->ob_has = 0;
      c->ob_hits = 0;
    }
  }
  int ob_confirmed = c->ob_has && c->ob_hits >= 8;
  double ob_x = 0.0, ob_dyn_cap = 0.0;
  if (ob_confirmed) {
    ob_x = c->ob_x;
    double oy = c->ob_y;
    double ow = c->ob_w;
    if (ob_x > 0.12 && ob_x < 1.20 && fabs(oy) < 0.55) {
      double lxr, y_route_obs;
      route_point_car(r, s + ob_x, &lxr, &y_route_obs);
      // Work with the obstacle's near lateral edge instead of its centre:
      // perspective makes the detected centre/width slightly biased, while
      // the edge facing the pass side is what the car must clear.
      double margin = CAR_HALF_WIDTH_M + 0.050;
      double dyl = oy - y_route_obs;
      double span_w = clampd((1.20 - ob_x) / 0.40, 0.0, 1.0);
      if (dyl >= -0.02) {
        // Obstacle on the left: pass on the right using its right edge.
        double y_pass = (oy - 0.5 * ow) - margin;
        if (y_route_obs > y_pass) {
          double delta = clampd(y_pass - y_route_obs, -0.065, 0.0);
          if (fabs(delta) > 0.002) {
            avoid_target = delta * span_w;
            obstacle_active = 1;
          }
        }
      } else {
        // Obstacle on the right: pass on the left using its left edge.
        double y_pass = (oy + 0.5 * ow) + margin;
        if (y_route_obs < y_pass) {
          double delta = clampd(y_pass - y_route_obs, 0.0, 0.13);
          if (delta > 0.002) {
            avoid_target = delta * span_w;
            obstacle_active = 1;
          }
        }
      }
      if (obstacle_active) ob_dyn_cap = ob_x < 0.55 ? 0.78 : 0.90;
    }
  }
  double alpha_ob = dt > 1e-4 ? 1.0 - exp(-dt / 0.12) : 0.2;
  c->avoid_offset += (avoid_target - c->avoid_offset) * alpha_ob;
  e_f -= c->avoid_offset;

  /* --- Speed profile: curvature lookahead + braking preview + obstacle. --- */
  double a_lat_cap = c->a_lat < 3.2 ? c->a_lat : 3.2;
  double k_ahead = fabs(kappa_f);
  if (c->adaptive && cam_ok && fabs(cam_kappa) > k_ahead)
    k_ahead = fabs(cam_kappa);
  if (k_ahead < 0.06) k_ahead = 0.06;
  double v_des = sqrt(a_lat_cap / k_ahead);
  static const double looks[6] = {0.15, 0.35, 0.60, 0.90, 1.25, 1.70};
  for (int i = 0; i < 6; ++i) {
    double kk = fabs(route_curvature(s + looks[i], ROUTE_CURV_H));
    if (kk > 0.05) {
      double vc = sqrt(a_lat_cap / kk);
      if (vc < c->corner_min) vc = c->corner_min;
      double v_allow = sqrt(vc * vc + 2.0 * c->a_brake * looks[i]);
      if (v_allow < v_des) v_des = v_allow;
    }
  }
  if (v_des > c->speed) v_des = c->speed;
  if (g_obstacle_route_s >= 0.0 &&
      route_s_dist(s, g_obstacle_route_s) < 0.90 && v_des > 0.95)
    v_des = 0.95;
  if (ob_dyn_cap > 0.0 && v_des > ob_dyn_cap) v_des = ob_dyn_cap;
  if (v_des < c->corner_min) v_des = c->corner_min;
  *v_out = v_des;

  /* --- LQR feedback with internal load-aware actuator observer. --- */
  double dt_use = dt > 1e-4 ? dt : 0.02;
  {
    double desired = c->last_delta_cmd;
    double d = (desired - c->steer_est)
               * (1.0 - exp(-dt_use / ACT_TAU_S));
    double lim = ACT_RATE_DEG_S * M_PI / 180.0 * dt_use;
    c->steer_est += clampd(d, -lim, lim);
  }
  double delta_ff = atan(WHEELBASE_M * kappa_f);
  delta_ff = clampd(delta_ff, -STEERING_LIMIT_RAD, STEERING_LIMIT_RAD);
  double u_state = c->steer_est - delta_ff;
  double k_lqr[3];
  route_lqr_gains(fabs(speed_est), k_lqr);
  double u_cmd = -(k_lqr[0] * e_f + k_lqr[1] * he_f + k_lqr[2] * u_state);
  double delta_cmd = delta_ff + u_cmd;
  // Command slew consistent with the loaded-servo rate; this removes
  // bang-bang reversals when the reference curvature reverses sign.
  double slew = 190.0 * M_PI / 180.0 * dt_use;
  delta_cmd = clampd(delta_cmd, c->last_delta_cmd - slew,
                     c->last_delta_cmd + slew);
  delta_cmd = clampd(delta_cmd, -STEERING_LIMIT_RAD, STEERING_LIMIT_RAD);
  double servo_cmd = clampd(delta_cmd * SERVO_DEG_PER_RAD,
                            -c->max_servo, c->max_servo);
  c->last_delta_cmd = servo_cmd / SERVO_DEG_PER_RAD;
  c->last_servo = servo_cmd;
  c->has_servo = 1;
  *servo_out = servo_cmd;
  *mode_out = c->adaptive ? "adaptive"
                          : ((cam_ok && fabs(e_diff) < 0.08) ? "route+cam"
                                                              : "route");

  dbg->e_route = e_route;
  dbg->he_route = he_route;
  dbg->e_cam = cam_e;
  dbg->he_cam = cam_he;
  dbg->e_fused = e_f;
  dbg->he_fused = he_f;
  dbg->kappa = kappa_f;
  dbg->kappa_cam = cam_kappa;
  dbg->e_diff = e_diff;
  dbg->he_diff = he_diff;
  dbg->avoid_offset = c->avoid_offset;
  dbg->obstacle_x = ob_x;
  dbg->obstacle_y = c->ob_y;
  dbg->obstacle_w = c->ob_w;
  dbg->steer_est_deg = c->steer_est * SERVO_DEG_PER_RAD;
  dbg->delta_ff_deg = delta_ff * SERVO_DEG_PER_RAD;
  dbg->u_cmd_deg = u_cmd * SERVO_DEG_PER_RAD;
  dbg->cam_ok = cam_ok;
  dbg->adaptive = c->adaptive;
  dbg->obstacle_found = ob_confirmed;
  dbg->obstacle_active = obstacle_active;
}

static double odom_channel(double current, double target, double dt) {
  double dv = (target - current) * (1.0 - exp(-dt / MOTOR_TAU_S));
  double lim = MOTOR_MAX_ACCEL * dt;
  dv = clampd(dv, -lim, lim);
  return clampd(current + dv, -MOTOR_MAX_SPEED, MOTOR_MAX_SPEED);
}

static void odom_step(Odometry* o, uint64_t capture_ns, int have_imu,
                      const c_api_imu_runtime_t* imu, double prev_left_cmd,
                      double prev_right_cmd, double* ds, double* dpsi,
                      double* dt_out) {
  double dt = 0.0;
  if (o->have_capture) {
    dt = (double)((int64_t)capture_ns - (int64_t)o->last_capture_ns) * 1e-9;
    dt = clampd(dt, 0.0, 0.5);
  }
  o->last_capture_ns = capture_ns;
  o->have_capture = 1;
  if (dt > 0.0) {
    o->v_left = odom_channel(o->v_left, prev_left_cmd, dt);
    o->v_right = odom_channel(o->v_right, prev_right_cmd, dt);
    o->v = 0.5 * (o->v_left + o->v_right);
  }
  double gz = o->last_gz;
  if (have_imu && imu) {
    if (!o->have_imu_ts || imu->ts_ns != o->last_imu_ts) {
      double val = (double)imu->gz;
      if (isfinite(val) && fabs(val) < 20.0) {
        gz = val; o->last_gz = val; o->have_gz = 1;
      }
      o->last_imu_ts = imu->ts_ns;
      o->have_imu_ts = 1;
    }
  }
  if (!o->have_gz) gz = o->v * tan(o->last_steer_rad) / WHEELBASE_M;
  *ds = o->v * dt;
  *dpsi = gz * dt;
  *dt_out = dt;
}

static void proc_put(uint8_t* img, int x, int y, uint8_t v) {
  if (x >= 0 && x < PROC_W && y >= 0 && y < PROC_H) img[y * PROC_W + x] = v;
}

static void proc_line(uint8_t* img, double x0, double y0, double x1, double y1,
                      uint8_t v, int thick) {
  double dx = x1 - x0, dy = y1 - y0;
  int n = (int)ceil(fmax(fabs(dx), fabs(dy)));
  if (n < 1) n = 1;
  for (int i = 0; i <= n; ++i) {
    int x = (int)lround(x0 + dx * i / n);
    int y = (int)lround(y0 + dy * i / n);
    for (int oy = -thick; oy <= thick; ++oy)
      for (int ox = -thick; ox <= thick; ++ox)
        proc_put(img, x + ox, y + oy, v);
  }
}

static void proc_disc(uint8_t* img, double x, double y, int r, uint8_t v,
                      int fill) {
  int ix = (int)lround(x), iy = (int)lround(y);
  for (int oy = -r; oy <= r; ++oy) {
    for (int ox = -r; ox <= r; ++ox) {
      int d2 = ox * ox + oy * oy;
      if (d2 > r * r) continue;
      if (!fill && d2 < (r - 1) * (r - 1)) continue;
      proc_put(img, ix + ox, iy + oy, v);
    }
  }
}

/* Project a ground point in car frame (x forward, y left, m) to camera px. */
static int proc_project(int gw, int gh, double x_car, double y_car,
                        double* u_out, double* v_out) {
  const double f = (gw * 0.5) / tan(CAM_HFOV_DEG * 0.5 * M_PI / 180.0);
  const double th = -CAM_MOUNT_PITCH_DEG * M_PI / 180.0;
  const double xf = x_car - CAM_MOUNT_X;
  const double depth = xf * cos(th) + CAM_MOUNT_Z * sin(th);
  if (depth <= 0.15) return 0;
  const double down = -xf * sin(th) + CAM_MOUNT_Z * cos(th);
  const double v = gh * 0.5 + (down / depth) * f;
  const double u = gw * 0.5 - (y_car / depth) * f;
  if (u < 0.0 || u >= gw || v < 0.0 || v >= gh) return 0;
  *u_out = u * PROC_W / gw;
  *v_out = v * PROC_H / gh;
  return 1;
}

static void build_proc_overlay(const uint8_t* gray, int gw, int gh,
                               const RouteState* r, const LaneObservation* obs,
                               const RouteDebug* dbg, const char* mode,
                               double servo_deg, double v_des, uint8_t* out) {
  // Downsample the grayscale camera frame to 320x180 (box average).
  for (int y = 0; y < PROC_H; ++y) {
    int y0 = y * gh / PROC_H;
    int y1 = (y + 1) * gh / PROC_H;
    if (y1 <= y0) y1 = y0 + 1;
    for (int x = 0; x < PROC_W; ++x) {
      int x0 = x * gw / PROC_W;
      int x1 = (x + 1) * gw / PROC_W;
      if (x1 <= x0) x1 = x0 + 1;
      int sum = 0, cnt = 0;
      for (int yy = y0; yy < y1; ++yy)
        for (int xx = x0; xx < x1; ++xx) {
          sum += gray[(size_t)yy * gw + xx];
          cnt++;
        }
      out[y * PROC_W + x] = (uint8_t)(cnt ? sum / cnt : 0);
    }
  }

  // Planned route ahead in car frame (outline + bright core).
  double pu[80], pv[80];
  int np = 0;
  const double cp = cos(r->yaw), sp = sin(r->yaw);
  for (double d = 0.02; d <= 2.2 && np < 80; d += 0.05) {
    double wx, wy;
    route_interp(r->progress + d, &wx, &wy);
    double dx = wx - r->x, dy = wy - r->y;
    double lx = cp * dx + sp * dy;
    double ly = -sp * dx + cp * dy;
    double u, v;
    if (proc_project(gw, gh, lx, ly, &u, &v)) {
      pu[np] = u;
      pv[np] = v;
      np++;
    }
  }
  for (int i = 1; i < np; ++i)
    proc_line(out, pu[i - 1], pv[i - 1], pu[i], pv[i], 25, 2);
  for (int i = 1; i < np; ++i)
    proc_line(out, pu[i - 1], pv[i - 1], pu[i], pv[i], 255, 0);

  // Camera lane-center observations (PathMap inputs).
  int nc = obs->nraw < 160 ? obs->nraw : 160;
  for (int i = 0; i < nc; ++i) {
    double u, v;
    if (proc_project(gw, gh, obs->rx[i], obs->ry[i], &u, &v))
      proc_disc(out, u, v, 1, 235, 1);
  }
  if (obs->has_target) {
    double u, v;
    if (proc_project(gw, gh, obs->tx, obs->ty, &u, &v)) {
      proc_line(out, u - 4, v, u + 4, v, 25, 2);
      proc_line(out, u, v - 4, u, v + 4, 25, 2);
      proc_line(out, u - 4, v, u + 4, v, 255, 0);
      proc_line(out, u, v - 4, u, v + 4, 255, 0);
    }
  }
  if (dbg->obstacle_found && dbg->obstacle_x > 0.05) {
    double u, v;
    if (proc_project(gw, gh, dbg->obstacle_x, dbg->obstacle_y, &u, &v)) {
      proc_disc(out, u, v, 8, 25, 0);
      proc_disc(out, u, v, 7, 255, 0);
      proc_line(out, u - 5, v - 5, u + 5, v + 5, 25, 1);
      proc_line(out, u - 5, v + 5, u + 5, v - 5, 25, 1);
      proc_line(out, u - 5, v - 5, u + 5, v + 5, 255, 0);
      proc_line(out, u - 5, v + 5, u + 5, v - 5, 255, 0);
    }
  }

  // Steering bar (bottom-left): center = straight, right/left = ±45°.
  double cx0 = 54.0, cy0 = PROC_H - 12.0;
  proc_line(out, 12, cy0, 96, cy0, 25, 2);
  proc_line(out, 12, cy0, 96, cy0, 220, 0);
  double kk = clampd(servo_deg / 45.0, -1.0, 1.0);
  double sx = cx0 + kk * 36.0;
  proc_line(out, sx, cy0 - 6, sx, cy0 + 6, 25, 2);
  proc_line(out, sx, cy0 - 6, sx, cy0 + 6, 255, 0);
  // Speed bar (bottom-right), 0..2.5 m/s.
  double spx = clampd(v_des / 2.5, 0.0, 1.0) * 64.0;
  proc_line(out, PROC_W - 88, cy0, PROC_W - 20, cy0, 25, 2);
  proc_line(out, PROC_W - 88, cy0, PROC_W - 88 + spx, cy0, 255, 1);
  // Status marks top-left: camera fit, adaptive map, obstacle active.
  proc_disc(out, 10, 10, 4, dbg->cam_ok ? 255 : 60, 1);
  proc_disc(out, 22, 10, 4, dbg->adaptive ? 255 : 60, dbg->adaptive ? 1 : 0);
  proc_disc(out, 34, 10, 4, dbg->obstacle_active ? 255 : 60, 1);
  proc_line(out, 40, 10, 150, 10, 25, 2);
  size_t mlen = strlen(mode);
  for (size_t i = 0; i < mlen && i < 30; ++i)
    proc_line(out, 46.0 + (double)i * 4.0, 7.0, 46.0 + (double)i * 4.0, 13.0,
              (uint8_t)((i & 1) ? 255 : 180), 1);
}

static void usage(const char* prog) {
  fprintf(stderr,
          "usage: %s [socket_path] [session] [--speed MPS] [--lateral-accel MPS2]\n"
          "          [--max-servo DEG] [--timeout SEC] [--local] [--debug]\n"
          "          [--no-proc] [--proc-every N]\n"
          "  socket_path/session default to FOGSIM_API_SOCK/FOGSIM_SESSION\n"
          "  default: full national2025 route (both roundabouts as full 360\n"
          "           self-intersecting rings, bottom-middle X loop) + LQR +\n"
          "           camera/obstacle adaptation\n"
          "  --local: legacy camera-only local centerline follower\n", prog);
}

int main(int argc, char** argv) {
  const char* sock = getenv("FOGSIM_API_SOCK");
  const char* session = getenv("FOGSIM_SESSION");
  int argi = 1;
  if (argi < argc && argv[argi][0] != '-') sock = argv[argi++];
  if (argi < argc && argv[argi][0] != '-') session = argv[argi++];
  if (!sock || !*sock) { usage(argv[0]); return 2; }
  double speed = 2.0, a_lat = 12.0, max_servo = 45.0, timeout = 60.0;
  int debug = 0, use_route = 1, proc_enabled = 1, proc_every = 1;
  for (int i = argi; i < argc; ++i) {
    if (!strcmp(argv[i], "--speed") && i + 1 < argc) speed = atof(argv[++i]);
    else if (!strcmp(argv[i], "--lateral-accel") && i + 1 < argc) a_lat = atof(argv[++i]);
    else if (!strcmp(argv[i], "--max-servo") && i + 1 < argc) max_servo = atof(argv[++i]);
    else if (!strcmp(argv[i], "--timeout") && i + 1 < argc) timeout = atof(argv[++i]);
    else if (!strcmp(argv[i], "--proc-every") && i + 1 < argc) proc_every = atoi(argv[++i]);
    else if (!strcmp(argv[i], "--local")) use_route = 0;
    else if (!strcmp(argv[i], "--debug")) debug = 1;
    else if (!strcmp(argv[i], "--no-proc")) proc_enabled = 0;
    else { fprintf(stderr, "unknown option: %s\n", argv[i]); usage(argv[0]); return 2; }
  }
  if (proc_every < 1) proc_every = 1;
  signal(SIGINT, on_sig);
  signal(SIGTERM, on_sig);
  c_api_sim_config_t sim_cfg;
  memset(&sim_cfg, 0, sizeof(sim_cfg));
  sim_cfg.socket_path = sock;
  sim_cfg.session = session;
  sim_cfg.timeout_s = 2;
  c_api_motor_param_t motor_p = {&sim_cfg};
  c_api_motor_runtime_t motor_r;
  memset(&motor_r, 0, sizeof(motor_r));
  c_api_motor_handle_t motor_h;
  memset(&motor_h, 0, sizeof(motor_h));
  c_api_servo_param_t servo_p = {&sim_cfg};
  c_api_servo_runtime_t servo_r;
  memset(&servo_r, 0, sizeof(servo_r));
  c_api_servo_handle_t servo_h;
  memset(&servo_h, 0, sizeof(servo_h));
  c_api_imu_param_t imu_p = {&sim_cfg};
  c_api_imu_runtime_t imu_r;
  memset(&imu_r, 0, sizeof(imu_r));
  c_api_imu_handle_t imu_h;
  memset(&imu_h, 0, sizeof(imu_h));
  c_api_fb_param_t fb_p = {&sim_cfg, 640, 360, 1, 80};
  c_api_fb_runtime_t fb_r;
  memset(&fb_r, 0, sizeof(fb_r));
  c_api_fb_handle_t fb_h;
  memset(&fb_h, 0, sizeof(fb_h));
  c_api_processed_param_t proc_p = {&sim_cfg};
  c_api_processed_runtime_t proc_r;
  memset(&proc_r, 0, sizeof(proc_r));
  c_api_processed_handle_t proc_h;
  memset(&proc_h, 0, sizeof(proc_h));
  int rc = 0;
  for (int tries = 0; tries < 60 && !g_stop; ++tries) {
    rc = c_api_motor_init(&motor_p, &motor_r, &motor_h);
    if (rc == 0) rc = c_api_servo_init(&servo_p, &servo_r, &servo_h);
    if (rc == 0) rc = c_api_imu_init(&imu_p, &imu_r, &imu_h);
    if (rc == 0) rc = c_api_fb_init(&fb_p, &fb_r, &fb_h);
    if (rc == 0) rc = c_api_processed_init(&proc_p, &proc_r, &proc_h);
    if (rc == 0) break;
    if (rc != ERR_INVALID_STATE) {
      fprintf(stderr, "init failed: %d\n", rc);
      return 1;
    }
    sleep_ms(500);
  }
  if (rc != 0) {
    fprintf(stderr, "init failed after retries: %d\n", rc);
    return 1;
  }
  const size_t cap = 2u * 1024u * 1024u;
  uint8_t* jpeg = (uint8_t*)malloc(cap);
  PathMap* map = (PathMap*)calloc(1, sizeof(PathMap));
  uint8_t* proc_gray = (uint8_t*)malloc((size_t)PROC_W * PROC_H);
  uint8_t* proc_jpg = (uint8_t*)malloc(262144);
  if (!jpeg || !map || !proc_gray || !proc_jpg) {
    free(jpeg); free(map); free(proc_gray); free(proc_jpg);
    return 1;
  }
  fb_r.buf = jpeg;
  fb_r.cap = (uint32_t)cap;
  LapController ctrl;
  ctrl_init(&ctrl, speed, max_servo, a_lat, 1.8, 2.0);
  Odometry odom;
  memset(&odom, 0, sizeof(odom));
  RouteState route;
  route_init(&route);
  double route_len = route_total_length();
  if (use_route)
    fprintf(stderr, "route mode: %d pts, %.2f m, start (%.3f, %.3f), yaw %.3f\n",
            FOGSIM_ROUTE_N, route_len, route.x, route.y, route.yaw);
  double t0 = now_sec(), last_log = t0;
  double last_left_cmd = 0.0, last_right_cmd = 0.0;
  double dist_tot = 0.0, pending_dist = 0.0, last_err = 0.0;
  uint32_t last_seq = 0;
  int have_seq = 0, armed = 0, low_frames = 0, finish_hits = 0;
  int finish_pending = 0, frame_idx = 0;
  int result = 0;
  while (!g_stop) {
    double now = now_sec();
    double elapsed = now - t0;
    if (elapsed > timeout) {
      fprintf(stderr, "timeout after %.0fs before finish detection\n", timeout);
      result = 1;
      break;
    }
    rc = c_api_get_fb(&fb_h);
    if (rc == ERR_QUEUE_EMPTY) { sleep_ms(10); continue; }
    if (rc != 0) { fprintf(stderr, "get_fb failed: %d\n", rc); result = 1; break; }
    uint32_t meta_seq = fb_r.seq;
    uint32_t meta_bytes = fb_r.bytes;
    uint64_t meta_capture_ns = fb_r.capture_ns;
    if (have_seq && meta_seq == last_seq) { sleep_ms(2); continue; }
    last_seq = meta_seq;
    have_seq = 1;
    int iw = 0, ih = 0, comp = 0;
    unsigned char* gray = stbi_load_from_memory(jpeg, (int)meta_bytes,
                                                &iw, &ih, &comp, 1);
    if (!gray) { fprintf(stderr, "jpeg decode failed (%u bytes)\n", meta_bytes); continue; }
    LaneObservation obs;
    analyze_lane(gray, 1, iw, ih, &obs);
    int have_imu = c_api_get_imu(&imu_h) == 0;
    double ds = 0.0, dpsi = 0.0, dt_sim = 0.0;
    odom_step(&odom, meta_capture_ns, have_imu, &imu_r, last_left_cmd,
              last_right_cmd, &ds, &dpsi, &dt_sim);
    RouteProj proj;
    memset(&proj, 0, sizeof(proj));
    if (dt_sim > 0.0) {
      dist_tot += fabs(ds);
      if (use_route) route_update_pose(&route, ds, dpsi);
    }
    if (use_route) route_project(&route, &proj);
    // The camera-local path map runs in both modes so route mode can use
    // lane observations as a cross-check and adapt when the map disagrees.
    if (dt_sim > 0.0) map_advance(map, ds, dpsi);
    map_add_observations(map, &obs);
    double servo_cmd = 0.0, v_des = 0.0;
    const char* mode = "warmup";
    RouteDebug dbg;
    memset(&dbg, 0, sizeof(dbg));
    if (use_route)
      route_control(&route, &proj, map, &obs, &ctrl, odom.v, dt_sim,
                    &servo_cmd, &v_des, &mode, &dbg);
    else
      ctrl_control(&ctrl, &obs, map, odom.v, odom.last_gz,
                   &servo_cmd, &v_des, &mode);
    double wheel_rad = clampd(servo_cmd / SERVO_DEG_PER_RAD,
                              -STEERING_LIMIT_RAD, STEERING_LIMIT_RAD);
    double diff = 0.5 * TRACK_WIDTH_M * tan(wheel_rad) / WHEELBASE_M;
    double v_left = clampd(v_des * (1.0 - diff), -MOTOR_MAX_SPEED, MOTOR_MAX_SPEED);
    double v_right = clampd(v_des * (1.0 + diff), -MOTOR_MAX_SPEED, MOTOR_MAX_SPEED);
    servo_r.angle_deg = (float)servo_cmd;
    motor_r.left_mps = (float)v_left;
    motor_r.right_mps = (float)v_right;
    c_api_set_servo(&servo_h);
    c_api_set_motorspeed(&motor_h);
    last_left_cmd = v_left; last_right_cmd = v_right;
    odom.last_steer_rad = wheel_rad;
    double err = (obs.cx != 0.0) ? obs.err : last_err;
    if (obs.cx != 0.0) last_err = err;
    if (proc_enabled && (frame_idx % proc_every) == 0) {
      build_proc_overlay(gray, iw, ih, &route, &obs, &dbg, mode,
                         servo_cmd, v_des, proc_gray);
      int pn = fogsim_jpeg_encode_gray(proc_gray, PROC_W, PROC_H, 70,
                                       proc_jpg, 262144);
      if (pn > 0) {
        proc_r.jpeg = proc_jpg;
        proc_r.len = (uint32_t)pn;
        proc_r.width = PROC_W;
        proc_r.height = PROC_H;
        proc_r.gray = 1;
        proc_r.quality = 70;
        proc_r.seq = meta_seq;
        proc_r.capture_ns = meta_capture_ns;
        c_api_send_processed(&proc_h);
      }
    }
    frame_idx++;
    stbi_image_free(gray);
    now = now_sec();
    elapsed = now - t0;
    if (!armed) {
      if (elapsed > 0.8 && obs.finish_score < 0.06) {
        low_frames++;
        if (low_frames >= 3) armed = 1;
      } else {
        low_frames = 0;
      }
    } else {
      /* Other complex-track markings can look zebra-like; in route mode only
       * accept the finish zebra after covering most of the full lap. */
      int near_finish = !use_route || route.progress >= 0.85 * route_len ||
                        (ctrl.adaptive && dist_tot >= 0.85 * route_len);
      if (obs.finish_score > 0.18 && elapsed > 5.0 && near_finish) finish_hits++;
      else finish_hits = 0;
      if (finish_hits >= 2 && !finish_pending) {
        finish_pending = 1; pending_dist = dist_tot;
      }
      if (finish_pending && dist_tot - pending_dist >= 0.45) {
        printf("LAP COMPLETE in %.1fs (seq=%u, map_pts=%d)\n",
               elapsed, meta_seq, map->n);
        fflush(stdout);
        result = 0;
        break;
      }
    }
    if (debug || now - last_log >= 1.0) {
      last_log = now;
      if (obs.cx != 0.0)
        printf("t=%5.1fs seq=%u mode=%s cx=%.0f err=%+.3f servo=%+5.1f "
               "v=%.2f map=%d idx=%d fin=%.2f armed=%d | e=%+.3f ec=%+.3f "
               "he=%+.3f cam=%d ad=%d ob=%d av=%+.3f ox=%.2f oy=%+.2f "
               "ow=%.2f dt=%.3f\n",
               elapsed, meta_seq, mode, obs.cx, err, servo_cmd, v_des,
               map->n, route.idx, obs.finish_score, armed,
               dbg.e_route, dbg.e_cam, dbg.he_route, dbg.cam_ok,
               dbg.adaptive, dbg.obstacle_found, dbg.avoid_offset,
               dbg.obstacle_x, dbg.obstacle_y, dbg.obstacle_w, dt_sim);
      else
        printf("t=%5.1fs seq=%u mode=%s cx=- err=%.3f servo=%+5.1f "
               "v=%.2f map=%d idx=%d fin=%.2f armed=%d | e=%+.3f ec=%+.3f "
               "he=%+.3f cam=%d ad=%d ob=%d av=%+.3f ox=%.2f oy=%+.2f "
               "ow=%.2f dt=%.3f\n",
               elapsed, meta_seq, mode, err, servo_cmd, v_des,
               map->n, route.idx, obs.finish_score, armed,
               dbg.e_route, dbg.e_cam, dbg.he_route, dbg.cam_ok,
               dbg.adaptive, dbg.obstacle_found, dbg.avoid_offset,
               dbg.obstacle_x, dbg.obstacle_y, dbg.obstacle_w, dt_sim);
      fflush(stdout);
    }
    sleep_ms(1);
  }
  if (result == 0 && g_stop) result = 130;
  motor_r.left_mps = 0.0f;
  motor_r.right_mps = 0.0f;
  servo_r.angle_deg = 0.0f;
  c_api_set_motorspeed(&motor_h);
  c_api_set_servo(&servo_h);
  free(jpeg);
  free(map);
  free(proc_gray);
  free(proc_jpg);
  return result;
}

