// Sets the four CD4051B multiplexers of the EIT board from serial commands.
// Pin map from the build guide (document 4, "Pinouts and addresses"):
//   U1 drive +  (drive_a): A D2,  B D3,  C D4
//   U2 drive -  (drive_b): A D5,  B D6,  C D7
//   U3 measure + (meas_a): A D8,  B D9,  C D10
//   U4 measure - (meas_b): A D11, B D12, C D13
// Electrode Ek is address k-1 on C B A (A is the lowest bit). INH is wired to ground.
//
// Serial, 115200 baud, one command per line:
//   "1 2 3 4"  drive E1 -> E2, measure E3 (+) and E4 (-). Reply: "ok 1 2 3 4"
//   "1 3"      same as the plan's task 5: drive pair 1 (E1->E2), measure pair 3 (E3, E4)
//   "?"        reply "eit_mux 1" and the current setting
// Anything else gets "err ..." and changes nothing.

const uint8_t PINS[4][3] = {
  {2, 3, 4},     // U1 drive +
  {5, 6, 7},     // U2 drive -
  {8, 9, 10},    // U3 measure +
  {11, 12, 13},  // U4 measure -
};

int current[4] = {1, 2, 3, 4};
char line[40];
uint8_t len = 0;

void setChip(uint8_t chip, int electrode) {
  uint8_t addr = electrode - 1;
  for (uint8_t bit = 0; bit < 3; bit++) {
    digitalWrite(PINS[chip][bit], (addr >> bit) & 1);
  }
}

void report(const char *word) {
  Serial.print(word);
  for (uint8_t k = 0; k < 4; k++) {
    Serial.print(' ');
    Serial.print(current[k]);
  }
  Serial.println();
}

void handle(char *s) {
  if (s[0] == '?') {
    report("eit_mux 1");
    return;
  }
  int v[4];
  int n = sscanf(s, "%d %d %d %d", &v[0], &v[1], &v[2], &v[3]);
  if (n == 2) {  // pair numbers, adjacent pattern
    int d = v[0], m = v[1];
    if (d < 1 || d > 8 || m < 1 || m > 8) {
      Serial.println("err pair out of range 1-8");
      return;
    }
    v[0] = d;
    v[1] = d % 8 + 1;
    v[2] = m;
    v[3] = m % 8 + 1;
  } else if (n != 4) {
    Serial.println("err send 4 electrode numbers, e.g. 1 2 3 4");
    return;
  }
  for (uint8_t k = 0; k < 4; k++) {
    if (v[k] < 1 || v[k] > 8) {
      Serial.println("err electrode out of range 1-8");
      return;
    }
  }
  for (uint8_t k = 0; k < 4; k++) {
    current[k] = v[k];
    setChip(k, v[k]);
  }
  report("ok");
}

void setup() {
  for (uint8_t c = 0; c < 4; c++)
    for (uint8_t b = 0; b < 3; b++) pinMode(PINS[c][b], OUTPUT);
  for (uint8_t k = 0; k < 4; k++) setChip(k, current[k]);
  Serial.begin(115200);
  report("eit_mux 1 ready");
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (len > 0) {
        line[len] = 0;
        handle(line);
        len = 0;
      }
    } else if (len < sizeof(line) - 1) {
      line[len++] = c;
    }
  }
}
