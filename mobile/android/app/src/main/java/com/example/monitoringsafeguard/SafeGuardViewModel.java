package com.example.monitoringsafeguard;

import android.content.Context;
import androidx.lifecycle.ViewModel;

/** Retains the repository across Activity recreation; SQLite survives process death. */
public final class SafeGuardViewModel extends ViewModel {
    private SafeGuardRepository repository;
    SafeGuardRepository repository(Context context,String origin,String user){
        if(repository==null)repository=new SafeGuardRepository(context,origin,user);
        return repository;
    }
    @Override protected void onCleared(){if(repository!=null)repository.close();}
}
