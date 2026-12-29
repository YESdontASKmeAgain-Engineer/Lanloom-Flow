package com.lanloom.flow;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * Minimal content provider that hands the downloaded update APK to the system
 * installer. Works without AndroidX (no FileProvider dependency).
 */
public class ApkFileProvider extends ContentProvider {

    public static final String AUTHORITY = "com.lanloom.flow.fileprovider";
    public static final String FILE_NAME = "lanloom-update.apk";

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        File file = new File(getContext().getCacheDir(), FILE_NAME);
        if (!"r".equals(mode) || !AUTHORITY.equals(uri.getAuthority()) || !("/"+FILE_NAME).equals(uri.getPath()) || !file.isFile()) {
            throw new FileNotFoundException(FILE_NAME);
        }
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public String getType(Uri uri) {
        return "application/vnd.android.package-archive";
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        return null;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }
}
