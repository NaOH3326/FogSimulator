/* Minimal baseline grayscale JPEG encoder (no external dependencies).
 *
 * Intended for the optional PUT_PROC debug return image in C clients, so a
 * single-file C99 example can push processed frames without OpenCV/libjpeg.
 * Encodes one 8-bit luminance component with the standard Annex-K quant and
 * Huffman tables (quality 1..100).
 */
#ifndef FOGSIM_JPEG_H
#define FOGSIM_JPEG_H

#include <math.h>
#include <stdint.h>
#include <string.h>

static const int fs_jpeg_qbase[64] = {
    16, 11, 10, 16, 24, 40, 51, 61,
    12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56,
    14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77,
    24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101,
    72, 92, 95, 98, 112, 100, 103, 99};

static const int fs_jpeg_zigzag[64] = {
    0, 1, 8, 16, 9, 2, 3, 10,
    17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34,
    27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36,
    29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46,
    53, 60, 61, 54, 47, 55, 62, 63};

static const uint8_t fs_jpeg_dc_bits[16] = {
    0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0};
static const uint8_t fs_jpeg_dc_vals[12] = {
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11};

static const uint8_t fs_jpeg_ac_bits[16] = {
    0x00, 0x02, 0x01, 0x03, 0x03, 0x02, 0x04, 0x03,
    0x05, 0x05, 0x04, 0x04, 0x00, 0x00, 0x01, 0x7d};
static const uint8_t fs_jpeg_ac_vals[162] = {
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06,
    0x13, 0x51, 0x61, 0x07, 0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xa1, 0x08,
    0x23, 0x42, 0xb1, 0xc1, 0x15, 0x52, 0xd1, 0xf0, 0x24, 0x33, 0x62, 0x72,
    0x82, 0x09, 0x0a, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x25, 0x26, 0x27, 0x28,
    0x29, 0x2a, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44, 0x45,
    0x46, 0x47, 0x48, 0x49, 0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59,
    0x5a, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6a, 0x73, 0x74, 0x75,
    0x76, 0x77, 0x78, 0x79, 0x7a, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89,
    0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9a, 0xa2, 0xa3,
    0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6,
    0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3, 0xc4, 0xc5, 0xc6, 0xc7, 0xc8, 0xc9,
    0xca, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda, 0xe1, 0xe2,
    0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xf1, 0xf2, 0xf3, 0xf4,
    0xf5, 0xf6, 0xf7, 0xf8, 0xf9, 0xfa};

typedef struct {
  uint8_t* buf;
  int cap;
  int len;
  uint32_t bitbuf;
  int bitcnt;
  int overflow;
  uint16_t dc_code[256];
  uint8_t dc_len[256];
  uint16_t ac_code[256];
  uint8_t ac_len[256];
} fs_jpeg_state;

static void fs_jpeg_byte(fs_jpeg_state* s, uint8_t b) {
  if (s->len >= s->cap) {
    s->overflow = 1;
    return;
  }
  s->buf[s->len++] = b;
}

static void fs_jpeg_word(fs_jpeg_state* s, uint16_t w) {
  fs_jpeg_byte(s, (uint8_t)(w >> 8));
  fs_jpeg_byte(s, (uint8_t)(w & 0xff));
}

static void fs_jpeg_bits(fs_jpeg_state* s, uint32_t bits, int nbits) {
  if (nbits <= 0) return;
  s->bitbuf = (s->bitbuf << nbits) | (bits & ((1u << nbits) - 1u));
  s->bitcnt += nbits;
  while (s->bitcnt >= 8) {
    int shift = s->bitcnt - 8;
    uint8_t b = (uint8_t)((s->bitbuf >> shift) & 0xffu);
    fs_jpeg_byte(s, b);
    if (b == 0xff) fs_jpeg_byte(s, 0x00);  // byte stuffing in scan data
    s->bitcnt -= 8;
  }
  if (s->bitcnt == 0) s->bitbuf = 0;
  else s->bitbuf &= (1u << s->bitcnt) - 1u;
}

static void fs_jpeg_flush_bits(fs_jpeg_state* s) {
  if (s->bitcnt > 0) {
    int pad = 8 - s->bitcnt;
    fs_jpeg_bits(s, (1u << pad) - 1u, pad);
  }
}

static void fs_jpeg_make_codes(const uint8_t* bits, const uint8_t* vals,
                               int nvals, uint16_t* codes, uint8_t* lens) {
  for (int i = 0; i < 256; ++i) {
    codes[i] = 0;
    lens[i] = 0;
  }
  int k = 0;
  uint32_t code = 0;
  for (int len = 1; len <= 16; ++len) {
    for (int i = 0; i < bits[len - 1]; ++i) {
      if (k >= nvals) return;
      uint8_t sym = vals[k++];
      codes[sym] = (uint16_t)code;
      lens[sym] = (uint8_t)len;
      code++;
    }
    code <<= 1;
  }
}

static int fs_jpeg_bitlen(int v) {
  int a = v < 0 ? -v : v;
  int n = 0;
  while (a > 0) {
    a >>= 1;
    n++;
  }
  return n;
}

static void fs_jpeg_emit_huff(fs_jpeg_state* s, const uint16_t* codes,
                              const uint8_t* lens, int sym) {
  int len = lens[sym & 0xff];
  if (len == 0) {
    s->overflow = 1;
    return;
  }
  fs_jpeg_bits(s, codes[sym & 0xff], len);
}

/* Baseline grayscale JPEG. Returns encoded size, or 0 on failure. */
static int fogsim_jpeg_encode_gray(const uint8_t* gray, int w, int h,
                                   int quality, uint8_t* out, int cap) {
  if (!gray || !out || w <= 0 || h <= 0 || cap < 128) return 0;
  fs_jpeg_state s;
  memset(&s, 0, sizeof(s));
  s.buf = out;
  s.cap = cap;
  fs_jpeg_make_codes(fs_jpeg_dc_bits, fs_jpeg_dc_vals, 12,
                     s.dc_code, s.dc_len);
  fs_jpeg_make_codes(fs_jpeg_ac_bits, fs_jpeg_ac_vals, 162,
                     s.ac_code, s.ac_len);

  int quality_clamped = quality < 1 ? 1 : (quality > 100 ? 100 : quality);
  int scale = quality_clamped < 50 ? 5000 / quality_clamped
                                   : 200 - 2 * quality_clamped;
  int qtab[64];
  for (int i = 0; i < 64; ++i) {
    int q = (fs_jpeg_qbase[i] * scale + 50) / 100;
    if (q < 1) q = 1;
    if (q > 255) q = 255;
    qtab[i] = q;
  }

  static const double pi = 3.14159265358979323846;
  double c[8][8];
  for (int u = 0; u < 8; ++u) {
    double alpha = u == 0 ? sqrt(1.0 / 8.0) : 0.5;
    for (int x = 0; x < 8; ++x) {
      c[u][x] = alpha * cos((2.0 * x + 1.0) * u * pi / 16.0);
    }
  }

  // SOI, APP0 (JFIF), DQT
  fs_jpeg_word(&s, 0xFFD8);
  fs_jpeg_word(&s, 0xFFE0);
  fs_jpeg_word(&s, 16);
  fs_jpeg_byte(&s, 'J'); fs_jpeg_byte(&s, 'F');
  fs_jpeg_byte(&s, 'I'); fs_jpeg_byte(&s, 'F');
  fs_jpeg_byte(&s, 0); fs_jpeg_byte(&s, 1);
  fs_jpeg_byte(&s, 1); fs_jpeg_byte(&s, 0);
  fs_jpeg_word(&s, 1); fs_jpeg_word(&s, 1);
  fs_jpeg_byte(&s, 0); fs_jpeg_byte(&s, 0);
  fs_jpeg_word(&s, 0xFFDB);
  fs_jpeg_word(&s, 67);
  fs_jpeg_byte(&s, 0);
  // DQT stores the quantization table in zigzag order.
  for (int i = 0; i < 64; ++i)
    fs_jpeg_byte(&s, (uint8_t)qtab[fs_jpeg_zigzag[i]]);

  // SOF0: 8-bit, single luminance component, 1x1 sampling
  fs_jpeg_word(&s, 0xFFC0);
  fs_jpeg_word(&s, 11);
  fs_jpeg_byte(&s, 8);
  fs_jpeg_word(&s, (uint16_t)h);
  fs_jpeg_word(&s, (uint16_t)w);
  fs_jpeg_byte(&s, 1);
  fs_jpeg_byte(&s, 1);
  fs_jpeg_byte(&s, 0x11);
  fs_jpeg_byte(&s, 0);

  // DHT: DC table 0 and AC table 0
  fs_jpeg_word(&s, 0xFFC4);
  fs_jpeg_word(&s, (uint16_t)(2 + 1 + 16 + 12));
  fs_jpeg_byte(&s, 0x00);
  for (int i = 0; i < 16; ++i) fs_jpeg_byte(&s, fs_jpeg_dc_bits[i]);
  for (int i = 0; i < 12; ++i) fs_jpeg_byte(&s, fs_jpeg_dc_vals[i]);
  fs_jpeg_word(&s, 0xFFC4);
  fs_jpeg_word(&s, (uint16_t)(2 + 1 + 16 + 162));
  fs_jpeg_byte(&s, 0x10);
  for (int i = 0; i < 16; ++i) fs_jpeg_byte(&s, fs_jpeg_ac_bits[i]);
  for (int i = 0; i < 162; ++i) fs_jpeg_byte(&s, fs_jpeg_ac_vals[i]);

  // SOS
  fs_jpeg_word(&s, 0xFFDA);
  fs_jpeg_word(&s, 8);
  fs_jpeg_byte(&s, 1);
  fs_jpeg_byte(&s, 1);
  fs_jpeg_byte(&s, 0x00);
  fs_jpeg_byte(&s, 0);
  fs_jpeg_byte(&s, 63);
  fs_jpeg_byte(&s, 0);

  double block[64], tmp[64];
  int prev_dc = 0;
  for (int by = 0; by < h; by += 8) {
    for (int bx = 0; bx < w; bx += 8) {
      for (int y = 0; y < 8; ++y) {
        int yy = by + y;
        if (yy >= h) yy = h - 1;
        for (int x = 0; x < 8; ++x) {
          int xx = bx + x;
          if (xx >= w) xx = w - 1;
          block[y * 8 + x] = (double)gray[(size_t)yy * w + xx] - 128.0;
        }
      }
      // Separable 2-D DCT.
      for (int y = 0; y < 8; ++y) {
        for (int u = 0; u < 8; ++u) {
          double sum = 0.0;
          for (int x = 0; x < 8; ++x) sum += block[y * 8 + x] * c[u][x];
          tmp[y * 8 + u] = sum;
        }
      }
      for (int u = 0; u < 8; ++u) {
        for (int v = 0; v < 8; ++v) {
          double sum = 0.0;
          for (int y = 0; y < 8; ++y) sum += tmp[y * 8 + u] * c[v][y];
          block[v * 8 + u] = sum;
        }
      }
      int zz[64];
      for (int k = 0; k < 64; ++k) {
        int nat = fs_jpeg_zigzag[k];
        double val = block[nat] / (double)qtab[nat];
        // Round to nearest; floor(val + 0.5) also maps tiny negative
        // floating-point residues (e.g. -1e-16) to 0 instead of -1.
        zz[k] = (int)floor(val + 0.5);
      }
      int diff = zz[0] - prev_dc;
      prev_dc = zz[0];
      int cat = fs_jpeg_bitlen(diff);
      fs_jpeg_emit_huff(&s, s.dc_code, s.dc_len, cat);
      if (cat > 0) {
        int bits = diff < 0 ? diff + ((1 << cat) - 1) : diff;
        fs_jpeg_bits(&s, (uint32_t)bits, cat);
      }
      int run = 0;
      for (int k = 1; k < 64; ++k) {
        int v = zz[k];
        if (v == 0) {
          run++;
          continue;
        }
        while (run > 15) {
          fs_jpeg_emit_huff(&s, s.ac_code, s.ac_len, 0xF0);
          run -= 16;
        }
        int ac_cat = fs_jpeg_bitlen(v);
        if (ac_cat > 10) {
          v = v < 0 ? -1023 : 1023;
          ac_cat = 10;
        }
        int sym = (run << 4) | ac_cat;
        fs_jpeg_emit_huff(&s, s.ac_code, s.ac_len, sym);
        int bits = v < 0 ? v + ((1 << ac_cat) - 1) : v;
        fs_jpeg_bits(&s, (uint32_t)bits, ac_cat);
        run = 0;
      }
      if (run > 0) fs_jpeg_emit_huff(&s, s.ac_code, s.ac_len, 0x00);
      if (s.overflow) return 0;
    }
  }
  fs_jpeg_flush_bits(&s);
  fs_jpeg_word(&s, 0xFFD9);
  if (s.overflow) return 0;
  return s.len;
}

#endif /* FOGSIM_JPEG_H */
