package org.acme.bank;
import jakarta.ws.rs.*;
/** Como las clases que genera ArC: copia las anotaciones y no es un endpoint propio. */
@Path("/accounts")
public class AccountResource_Bean {
    @GET public String list() { return "[]"; }
}
