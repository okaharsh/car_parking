# Presenter notes

About 20 seconds of animation per scene, 6 to 7 minutes in total.

1. **A crowded orbit.** These are real catalogued objects. The red pair, 30802 and 33741, is our example throughout.
2. **Public orbit data comes in.** We start from public CelesTrak records. They have no error estimate. White is real, blue is predicted, gold is simulated.
3. **Predicting where objects will be.** (Four presses, one per model.) SGP4 computes positions from each public record and screens the catalogue. For the short encounter window, Cowell integration with J2 steps the motion forward; leaving J2 out would move the prediction 11.6 km in 30 minutes. A small Ridge Regression correction helped one object and hurt the other, so no decision uses it.
4. **Correcting predictions with sensor readings.** (Four presses.) The prediction and 31 simulated readings go into two filters. The EKF replaces the curve near its estimate with a straight line. The UKF keeps the curve and sends sample points through it: 13 for our six-number state. On our test both end about 153 m from the simulated reference, so VYOMA's decisions use the EKF and the UKF serves as a check. The curve on screen is a teaching picture, not our orbit.
5. **Finding close approaches.** SGP4 predicts 3,154 of 3,158 catalogued orbits over 4 hours. We found 467 fast crossings within 10 km. Our example pair, from the 7 Dec replay, passes at a predicted 3.396 km.
6. **Three sensors.** A telescope gives direction, a LiDAR gives distance, a radar gives distance and range rate. All are simulated.
7. **Optical sensor.** (Three presses.) It sends nothing and waits for reflected sunlight, so it needs a dark site, a sunlit object and at least 15 degrees of elevation. The current schedule does not select it.
8. **LiDAR sensor.** (Three presses.) A laser pulse goes out and back; half the round-trip time at the speed of light is the distance. 15 m simulated noise. It says nothing sideways.
9. **Radar sensor.** (Three presses.) The echo delay gives distance and the Doppler shift gives range rate. It works day or night, up to 3,500 km in the model.
10. **Intelligent retasking.** (Four presses.) First the planner ranks the objects: 33741 scores 0.83 and 30802 0.69. Then it lists 18 possible looks and 10 are feasible. Each gets a score from information gained, urgency, the close approach, suitability and cost. It keeps the best set that obeys the sensor limits: radar and LiDAR on 30802 first, then on 33741 twice. Nothing real is commanded.
11. **Performance and conclusion.** (Three presses.) In 2,000 simulated scenarios at a 5 km threshold, EIG reached 85.00% accuracy, 79.41% precision, 80.27% recall and 79.84% F1. Against Round Robin it caught 18 more real close approaches and raised 15 more false alerts. The recall gain is measurable; the accuracy and F1 gains are not significant. Real data is needed before any real-world claim.

## Likely questions

- **Do you calculate collision probability?** No. Public data has no covariance, so we use distance bands only.
- **Which orbit models do you use?** SGP4 for the catalogue and screening. Cowell with J2 for the short estimation arc.
- **EKF or UKF?** Both are implemented. Scene 4 compares them; decisions use the EKF.
- **Where is the machine learning?** A Ridge Regression ensemble, not a neural network, is tested separately against a simulated J2 to J4 plus drag reference model. Screening and the sensor planner do not use it.
- **Is retasking better than simple alternation?** It had higher recall (80.27% against 77.84%) with more false alerts. Overall accuracy and F1 were not significantly different.
- **Is that the same planner as scene 10?** No. The benchmark is a separate closed-loop experiment of the EIG strategy; scene 10 shows the multi-sensor planner.
