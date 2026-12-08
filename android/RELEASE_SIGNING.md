# Release signing for Nirapod AI

Release APKs are currently signed with the debug key. To sign with your own key (needed for Google Play and for safe updates):

1. Create the key once (run in a terminal; you will choose the passwords yourself):

   ```
   keytool -genkey -v -keystore %USERPROFILE%\nirapod-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias nirapod
   ```

2. Create `android/key.properties` (already ignored by Git — never commit it):

   ```
   storePassword=<the store password you chose>
   keyPassword=<the key password you chose>
   keyAlias=nirapod
   storeFile=C:\\Users\\Admin\\nirapod-release.jks
   ```

3. Build as usual (`flutter build apk --release --split-per-abi ...`). Gradle picks up the release key automatically.

Back up the `.jks` file and its passwords somewhere safe. If they are lost, future updates cannot be installed over the existing app.
