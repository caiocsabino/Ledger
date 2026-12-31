# Builds the sandbox sample against the ledger framework in ../../cpp and cpp2json (git submodule).
CXX      ?= clang++
ROOT     := ../..
LEDGER   := $(ROOT)/cpp
CPP2JSON := $(ROOT)/externals/cpp2json
CXXFLAGS := -std=c++17 -O1 -g -Wall -Wno-deprecated-copy -pthread \
            -I$(LEDGER)/include -I$(CPP2JSON) -IShared
BUILD    := build

# the framework library: main.cpp and LineSocket.cpp belong to the game binaries the server builds
LEDGER_SRC := $(filter-out %/main.cpp %/LineSocket.cpp,$(wildcard $(LEDGER)/src/*.cpp))
SHARED_SRC := $(wildcard Shared/*.cpp)
OBJS := $(patsubst %.cpp,$(BUILD)/%.o,$(notdir $(LEDGER_SRC) $(SHARED_SRC)))
HEADERS := $(wildcard $(LEDGER)/include/ledger/*.h) $(wildcard Shared/*.h) $(CPP2JSON)/cpp2json.h

vpath %.cpp $(LEDGER)/src Shared

all: $(BUILD)/sandbox_server $(BUILD)/sandbox_client $(BUILD)/stress_tests $(BUILD)/random_test $(BUILD)/fixed_test

$(CPP2JSON)/cpp2json.h:
	@echo "cpp2json submodule missing: run 'git submodule update --init' in the repository root" >&2; exit 1

$(BUILD)/%.o: %.cpp $(HEADERS) | $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/sandbox_server: Server/main.cpp $(OBJS)
	$(CXX) $(CXXFLAGS) $^ -o $@
$(BUILD)/sandbox_client: Client/main.cpp $(OBJS)
	$(CXX) $(CXXFLAGS) $^ -o $@
$(BUILD)/stress_tests: Tests/stress_tests.cpp $(OBJS)
	$(CXX) $(CXXFLAGS) $^ -o $@

$(BUILD)/random_test: Tests/random/random_test.cpp $(BUILD)/LedgerJson.o $(HEADERS) | $(BUILD)
	$(CXX) $(CXXFLAGS) Tests/random/random_test.cpp $(BUILD)/LedgerJson.o -o $@

$(BUILD)/fixed_test: Tests/fixed/fixed_test.cpp $(LEDGER)/include/ledger/DeterministicFixed.h | $(BUILD)
	$(CXX) $(CXXFLAGS) Tests/fixed/fixed_test.cpp -o $@

test: all
	./Tests/run_compile_fail.sh "$(CXX)" "$(CXXFLAGS)"
	$(BUILD)/stress_tests
	$(BUILD)/random_test
	python3 Tests/random/reference_random.py $(BUILD)/random_test
	$(BUILD)/fixed_test
	python3 Tests/fixed/reference_fixed.py $(BUILD)/fixed_test

demo: all
	./Tests/demo.sh

clean:
	rm -rf $(BUILD)

.PHONY: all test demo clean
