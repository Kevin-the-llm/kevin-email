plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

android {
    namespace = "io.github.kevin_the_llm.kevinmail"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "io.github.kevin_the_llm.kevinmail"
        // Android 8, as kevin-texts: foreground-service channels and the
        // Keystore's AES-GCM keys.
        minSdk = 26
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
        // arm64 (phones) and x86_64 (the emulator).
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }

    buildTypes {
        release {
            // No signing here, on purpose. CI builds an UNSIGNED APK and
            // signs it in the release workflow with the release key.
            signingConfig = null
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}

// The lock file lists every library that ships in the release APK, with its
// exact version, so the dependency scan in security.yml can check them all.
// Build tools are left out: they never reach a phone. As kevin-texts.
configurations.matching { it.name == "releaseRuntimeClasspath" }.configureEach {
    resolutionStrategy.activateDependencyLocking()
}

tasks.register("checkLockedLibraries") {
    val shipped = configurations.named("releaseRuntimeClasspath")
    doLast { shipped.get().resolvedConfiguration.rethrowFailure() }
}

dependencies {
    // Notifications, the same on every Android version.
    implementation("androidx.core:core-ktx:1.20.0")
    // Google's sign-in, to add a Gmail account (GoogleSignIn.kt).
    implementation("com.google.android.gms:play-services-auth:21.6.0")
}
