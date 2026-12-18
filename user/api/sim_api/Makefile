CC ?= cc
CFLAGS ?= -O2 -std=c99 -Wall -Wextra -fPIC -pthread
BUILD := build
LIB_SO := $(BUILD)/libsim_api.so
LIB_A := $(BUILD)/libsim_api.a

.PHONY: all clean

all: $(LIB_SO) $(LIB_A)

$(BUILD):
	mkdir -p $(BUILD)

$(LIB_SO): sim_api.c sim_api.h | $(BUILD)
	$(CC) $(CFLAGS) -shared -I. sim_api.c -o $(LIB_SO)

$(BUILD)/sim_api.o: sim_api.c sim_api.h | $(BUILD)
	$(CC) $(CFLAGS) -I. -c sim_api.c -o $(BUILD)/sim_api.o

$(LIB_A): $(BUILD)/sim_api.o
	ar rcs $(LIB_A) $(BUILD)/sim_api.o

clean:
	rm -rf $(BUILD)
