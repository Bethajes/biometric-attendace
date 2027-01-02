# Security limits of the fingerprint sensor

For the Grow R503Pro chosen in [hardware selection](hardware-selection.md). Written on 2 January 2027 from its [user manual, version 1.1](https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2024/08/R503Pro-fingerprint-module-user-manual-V1.1.pdf). Not yet tested on a real sensor.

**In short:** the sensor matches fingers by itself, so fingerprints do not have to leave the terminal. It does not protect them from a person who opens the case. The terminal has to do that.

| Question | Answer | Basis |
| --- | --- | --- |
| Can stored fingerprints be read out? | **Yes.** `LoadChar` followed by `UpChar` sends a stored template to whatever is connected. | Manual |
| Can a fingerprint image be read out? | Yes, the last one taken, with `UpImage`. | Manual |
| Is the link encrypted? | No encryption is described. It is plain serial at 57,600 baud. | Manual |
| What protects the commands? | A 4-byte password, sent as plain bytes at every power-on. It is `00000000` from the factory. | Manual |
| Are templates encrypted inside the sensor? | The manual does not say. Assume they are not. | No information |
| Does it detect fake fingers? | The manual does not mention it. Assume it does not. | No information |
| Can someone swap the sensor? | Yes. Nothing in the protocol proves which sensor is answering. | Manual |

A template is not a picture, but it still identifies a person and cannot be changed after a leak. Treat it like the fingerprint itself.

## What the terminal must do

**Firmware (phase 7)**

1. Set a random password in each sensor at first setup, different in every terminal. Keep it in the processor's encrypted storage. A forgotten password makes the sensor unusable, so store it before sending it.
2. Never use `UpChar` or `UpImage`. Leave them out of the production firmware, so that no server command can ask for them.
3. Send the server only the slot number, the match score and the time.
4. Search for an existing match before storing a new finger, to catch one person enrolled twice.
5. Check the number of stored templates against the terminal's own list at start-up. If they differ, stop accepting scans and report it. This also catches a simple sensor swap.
6. Delete a template as soon as the person leaves or withdraws consent, and confirm it to the server.

**Board and case (phase 8)**

1. Keep the sensor cable inside the case, and use screws that need a special tool.
2. Fit a switch that notices the case being opened, and keep it powered from the battery. On opening, record the event, report it, and refuse scans until an administrator confirms. Erasing all fingerprints is a possible stricter setting, but it forces everyone to enroll again.
3. Do not bring the sensor's wires to an outside connector or a labelled test point.

**Organization**

1. Written consent before enrollment, with a PIN or card for people who refuse.
2. For higher-risk sites, place the terminal where others can see it, or use PIN and finger together.

## What remains

Even with all of this, a skilled person with an opened terminal and time can probably read the fingerprints stored in it, and a good copy of a finger may be accepted. Tell customers so. Sites that cannot accept it need a sensor with an encrypted link and fake finger detection, such as the Suprema SFM Slim.

Do not describe the terminal as "tamper-proof" or its fingerprints as "impossible to extract".

## Tests to run

On the third sensor of the development order:

1. Listen to the wires at power-on and confirm whether the password is readable.
2. With and without the password, try to read out a stored template.
3. Enroll on one sensor, move it to another terminal, and check that the terminal notices.
4. Try a silicone or gelatine copy of a volunteer's finger, with their consent.
5. Record each result here as tested on hardware.
