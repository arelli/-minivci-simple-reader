"""Plain-language explanations for each reading, with rough 'healthy' figures for a typical petrol car
(warm engine at idle unless stated). They are guides, not factory specifications - check your car's manual.
Brand-specific remarks name the car they were observed on."""

INFO = {
    "MIL": ("Malfunction Indicator Lamp",
            "The check-engine light. ON means the ECU has confirmed an emissions-related fault and stored a code.",
            "OFF."),
    "DTC count": ("Stored fault codes",
                  "How many confirmed fault codes the engine ECU currently has stored.",
                  "0."),
    "Fuel system 1": ("Fuel control loop status",
                      "CL (closed loop) = the ECU is correcting the mixture using the front O2 sensor. "
                      "OL = open loop: normal when cold, at full throttle or when coasting with fuel cut; "
                      "'OL-fault' / 'CL-fault' mean the ECU is ignoring a sensor because of a fault.",
                      "CL once warm (after ~1-2 min), OL briefly on cold start and at wide-open throttle."),
    "Fuel system 2": ("Fuel control loop, bank 2", "Only used on engines with two cylinder banks (V6, V8...).", "'-' on inline engines."),
    "Calc load": ("Calculated engine load",
                  "How hard the engine is working, as a % of its maximum air intake at this rpm. "
                  "Computed by the ECU from MAP and rpm.",
                  "Idle ~15-25 %. Cruise 25-50 %. Full throttle 80-100 %. High load at idle can mean extra drag "
                  "(A/C, alternator) or a mechanical problem."),
    "Coolant temp": ("Engine coolant temperature",
                     "From the coolant sensor. The ECU uses it for cold-start enrichment, idle speed and fan control.",
                     "80-100 C warm. The fan typically cuts in around 95-100 C. Slow warm-up or <75 C on the road "
                     "suggests a stuck-open thermostat. A value of -40 C means an open circuit."),
    "Short FT B1": ("Short-term fuel trim",
                    "The ECU's instant mixture correction from the front O2 sensor. Positive = adding fuel "
                    "(engine running lean), negative = removing fuel (running rich). It swings constantly in closed loop.",
                    "Swinging around 0, within about +/-10 %."),
    "Long FT B1": ("Long-term fuel trim",
                   "The learned, slowly-changing mixture correction. Add it to short-term trim to see the total "
                   "correction. A large total is one of the best clues for air leaks, weak fuel pressure, "
                   "injector or MAP problems.",
                   "Within +/-10 %. Above +10 % = lean (air leak, low fuel pressure, clogged injector). "
                   "Below -10 % = rich (leaking injector, MAP reading high, purge valve stuck open)."),
    "MAP": ("Manifold absolute pressure",
            "Pressure in the intake manifold behind the throttle. Low = strong vacuum. On cars without a MAF sensor "
            "(e.g. Toyota Aygo 1.0) it is the main air measurement: fuel is calculated from MAP + rpm + intake "
            "temperature.",
            "Idle 25-35 kPa. Engine off / full throttle ~ outside air pressure (about 95-101 kPa). "
            "High idle MAP suggests a vacuum leak, worn engine or late timing; jumpy MAP suggests a misfire."),
    "Engine speed": ("Engine rpm", "Crankshaft speed from the crank position sensor.",
                     "Warm idle typically 650-900 rpm (higher when cold or with A/C on). A few tens of rpm of wobble is normal; "
                     "3-cylinder engines wobble a bit more."),
    "Vehicle speed": ("Vehicle speed", "From the wheel/gearbox speed sensor, as the ECU sees it.",
                      "Should match the speedometer."),
    "Ignition advance": ("Spark timing advance",
                         "How many degrees before top-dead-centre cylinder 1 fires. The ECU varies it constantly "
                         "for idle stability and to avoid knock.",
                         "Idle ~0-15 deg and jumping around (that is the ECU stabilising idle). Cruise 20-40 deg. "
                         "Low advance under load can mean knock retard (bad fuel, carbon, knock sensor)."),
    "Intake air temp": ("Intake air temperature",
                        "Air temperature in the intake. Used to correct fuelling for air density.",
                        "Near outside temperature when driving, 10-30 C above it at idle in a hot engine bay. "
                        "-40 C = open circuit."),
    "MAF": ("Mass air flow", "Air mass entering the engine, measured by the MAF sensor (not fitted on every car).",
            "Roughly 2-4 g/s per litre of engine size at idle; rises with rpm and load."),
    "Throttle pos": ("Throttle position",
                     "Throttle plate opening from the throttle position sensor. Shown as % of the sensor's full range, "
                     "so it usually never reads exactly 0 or 100.",
                     "Closed ~8-12 %, full throttle ~80-90 %. Should rise smoothly with the pedal, no jumps."),
    "O2 B1S1": ("Front O2 sensor voltage (before catalyst)",
                "Oxygen sensor before the catalyst (narrow-band on most petrol cars). ~0.1 V = lean, ~0.8-0.9 V = rich. The ECU keeps it switching back and "
                "forth around 0.45 V in closed loop.",
                "Switching between ~0.1 and ~0.8 V several times a second at 2500 rpm. Stuck low = lean or dead "
                "sensor; stuck high = rich; slow switching = ageing sensor (P0133)."),
    "O2 B1S1 trim": ("Front O2 sensor fuel trim", "Fuel trim associated with the front sensor (mirrors short-term trim).",
                     "Around 0 %, like short-term trim."),
    "O2 B1S2": ("Rear O2 sensor voltage (after catalyst)",
                "Monitors the catalytic converter. A healthy catalyst stores oxygen, so this sensor stays fairly "
                "steady while the front one switches.",
                "Fairly steady, typically 0.5-0.8 V when warm. If it switches as fast as the front sensor, the "
                "catalyst is worn (P0420)."),
    "O2 B1S2 trim": ("Rear O2 sensor fuel trim", "Usually not used for trim ('unused').", "'unused'."),
    "Run time": ("Time since engine start", "Seconds since the engine was started.", ""),
    "Distance w/ MIL": ("Distance driven with check-engine light on",
                        "Kilometres driven since the check-engine light came on.", "0."),
    "EVAP purge cmd": ("EVAP purge valve command",
                       "How open the ECU commands the charcoal-canister purge valve (fuel vapour back into the engine).",
                       "0 % at idle when cold, opens when warm and driving."),
    "Warm-ups since clear": ("Warm-ups since codes cleared",
                             "Engine warm-up cycles since fault codes were last cleared or the battery disconnected.",
                             "Low numbers mean codes were cleared recently."),
    "Distance since clear": ("Distance since codes cleared",
                             "Kilometres since fault codes were last cleared or the battery disconnected.",
                             "A very small number on a used car means someone cleared codes recently."),
    "Baro pressure": ("Barometric pressure", "Outside air pressure.", "~95-103 kPa (lower at altitude)."),
    "ECU voltage": ("Control module supply voltage", "Battery voltage as seen by the ECU.",
                    "13.5-14.7 V running, 12.2-12.8 V engine off."),
    "Absolute load": ("Absolute load", "Air mass per intake stroke as % of a full-load stroke.", ""),
    "Lambda cmd": ("Commanded air-fuel ratio (lambda)", "1.0 = chemically ideal mixture.", "1.00 in closed loop."),
    "Rel throttle": ("Relative throttle position", "Throttle position relative to its learned closed position.", ""),
    "Ambient temp": ("Ambient air temperature", "Outside air temperature.", ""),
    "Abs throttle B": ("Throttle position sensor B", "Second throttle sensor (electronic throttles).", ""),
    "Accel pedal D": ("Accelerator pedal position D", "Pedal sensor (electronic throttles).", ""),
    "Throttle actuator cmd": ("Commanded throttle", "Throttle opening the ECU asks for (electronic throttles).", ""),
    "O2 sensors present": ("Oxygen sensors fitted", "Which O2 sensors the ECU reports as installed.", "e.g. B1S1 B1S2."),
    "OBD standard": ("OBD standard", "Which diagnostic standard the car was certified to. EOBD = European OBD.", "EOBD."),
    # ---- more standard readings (shown only if your car supports them)
    "Short FT B2": ("Short-term fuel trim, bank 2", "As 'Short FT B1' for the second cylinder bank.", "Around 0, +/-10 %."),
    "Long FT B2": ("Long-term fuel trim, bank 2", "As 'Long FT B1' for the second cylinder bank.", "Within +/-10 %."),
    "Fuel pressure": ("Fuel pressure", "Fuel pressure (gauge) where the car reports it.", "Car-specific."),
    "Fuel rail pressure": ("Fuel rail pressure", "Pressure in the injector rail. Very high on direct-injection petrol "
                           "and diesel engines.", "Diesel idle ~25,000-35,000 kPa; port-injection petrol ~300-400 kPa."),
    "Fuel rail pressure (rel)": ("Fuel rail pressure relative to manifold", "", ""),
    "Fuel rail abs pressure": ("Fuel rail absolute pressure", "", ""),
    "EGR commanded": ("Commanded EGR", "How open the ECU wants the exhaust gas recirculation valve.", "0 % at idle."),
    "EGR error": ("EGR error", "Difference between commanded and actual EGR.", "Near 0 %."),
    "Fuel level": ("Fuel tank level", "Fuel level as the ECU sees it.", ""),
    "EVAP vapour pressure": ("Fuel tank vapour pressure", "Used by the EVAP leak test.", "Close to 0 Pa."),
    "Catalyst temp B1S1": ("Catalyst temperature", "Estimated or measured catalytic converter temperature.",
                           "~400-800 C when warm and driving."),
    "Time with MIL on": ("Minutes with check-engine light on", "", "0."),
    "Time since codes cleared": ("Minutes since codes cleared", "Small numbers mean codes were cleared recently.", ""),
    "Fuel type": ("Fuel type", "", ""),
    "Ethanol content": ("Ethanol in fuel", "Flex-fuel cars only.", "E5/E10 petrol: 5-10 %."),
    "Engine oil temp": ("Engine oil temperature", "", "~90-110 C when warm."),
    "Fuel rate": ("Fuel consumption rate", "Litres per hour as calculated by the ECU.", "Idle ~0.5-1 L/h for a small car."),
    "Driver demand torque": ("Torque requested by the driver", "% of reference torque.", ""),
    "Actual engine torque": ("Actual engine torque", "% of reference torque.", ""),
    "Odometer": ("Odometer", "Distance the ECU reports (newer cars only).", ""),
    "Rel accel pedal": ("Relative accelerator pedal position", "", ""),
    "Hybrid battery remaining": ("Hybrid battery charge", "", ""),
    "Injection timing": ("Fuel injection timing", "Diesel engines.", ""),
    # ---- Toyota-specific (mode 21) values found on a 2013 Toyota Aygo. Meaning inferred from behaviour, NOT
    #      confirmed; other cars may use the same IDs for different things.
    "Toyota 21 E5": ("Toyota extra E5 - probably idle air control (IAC) valve position",
                     "Toyota-only value. Sits at ~67-71 at warm idle (Techstream showed 'IAC Step Position' = 73) "
                     "and rises on throttle blips and when the ECU adds idle air. Unverified.",
                     "~65-75 warm idle. Creeping high = ECU fighting a dirty throttle body or low idle."),
    "Toyota 21 E4": ("Toyota extra E4 - follows engine load (likely injector time)",
                     "Toyota-only value. ~19 at idle, 50-65 under load. If it is injector time in Toyota's "
                     "0.128 ms steps, 19 = ~2.4 ms (Techstream showed 2.3 ms). Unverified.", "~15-22 at idle."),
    "Toyota 21 E8": ("Toyota extra E8 - status flags (3 bytes)",
                     "Toyota-only switch/status bits. Bits flip between idle and driving. Watch the 'bits' row while "
                     "pressing the brake, A/C, lights or steering to find which bit is which. Unverified.", ""),
    "Toyota 21 E8 bits": ("Toyota extra E8 as bits", "Same as E8, shown bit by bit (left = most significant).", ""),
    "Toyota 21 E9": ("Toyota extra E9 - possibly misfire counters",
                     "Toyota-only, 4 bytes, all zero on a healthy engine. Techstream lists 'Cylinder #1-#4 misfire "
                     "count', so this may be them. Unverified.", "0."),
    "Toyota 21 E9 bits": ("Toyota extra E9 as bits", "Same as E9, bit by bit.", ""),
    "Toyota 21 EB": ("Toyota extra EB - running counter",
                     "Toyota-only value that counts up and wraps around (~0-270). Probably an internal counter.", ""),
    "Toyota 21 EF": ("Toyota extra EF - status flags (3 bytes)",
                     "Toyota-only status bits; one bit sets under high load. Unverified.", ""),
    "Toyota 21 EF bits": ("Toyota extra EF as bits", "Same as EF, bit by bit.", ""),
    "Toyota 21 B0": ("Toyota extra B0", "Toyota-only, constant so far (1).", ""),
    "Toyota 21 D1": ("Toyota extra D1", "Toyota-only, constant so far (1).", ""),
    "Toyota 21 E1": ("Toyota extra E1", "Toyota-only, constant so far (0).", ""),
    "Mic level": ("Microphone sound level",
                  "Loudness picked up by the laptop microphone while recording, in dB relative to full scale "
                  "(0 dBFS = loudest possible, -90 = silence). Graph it next to rpm or speed to line up noises "
                  "(knocks, squeals, rattles) with what the engine was doing. The sound itself is saved next to "
                  "the recording and plays back in sync.",
                  "Quiet cabin ~ -60 dBFS; engine revving / talking -40 to -20 dBFS."),
    "Battery (cable)": ("Battery voltage at the OBD socket", "Measured by the cable (not every cable can).",
                        "12.2-12.8 V engine off, 13.5-14.7 V running."),
    "_event": ("Event marker", "Things that happened during a recording (connects, fault-code reads).", ""),
}


for _n in range(1, 9):
    INFO["O2 S%d lambda" % _n] = ("Wide-band O2 sensor %d: lambda" % _n,
                                  "Air-fuel ratio measured by a wide-band sensor. 1.00 = ideal mixture, below = rich, "
                                  "above = lean.", "~1.00 in closed loop; >1.5 when coasting (fuel cut).")
    INFO["O2 S%d voltage" % _n] = ("Wide-band O2 sensor %d: voltage" % _n, "Sensor voltage reported with the lambda.", "")
    INFO["O2 S%d lambda (wb)" % _n] = INFO["O2 S%d lambda" % _n]
    INFO["O2 S%d current" % _n] = ("Wide-band O2 sensor %d: pump current" % _n, "0 mA = ideal mixture.", "")
for _k in ("B2S1", "B1S2", "B2S2"):
    INFO["Catalyst temp " + _k] = INFO["Catalyst temp B1S1"]


def describe(name):
    full, what, typical = INFO.get(name, (name, "No description yet - double-click to add your own notes.", ""))
    return full, what, typical
