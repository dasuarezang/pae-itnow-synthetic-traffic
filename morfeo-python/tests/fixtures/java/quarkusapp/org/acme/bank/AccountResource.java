package org.acme.bank;
import jakarta.ws.rs.*;
import org.jboss.resteasy.reactive.*;
/** Quarkus REST: @RestQuery, @RestForm y una variable de ruta sin anotar. */
@Path("/accounts")
public class AccountResource {
    public record Account(String iban, long balanceCents) { }
    @GET public String list(@RestQuery String owner) { return "[]"; }
    @GET @Path("/{iban}") public Account one(String iban, @RestHeader("X-Channel") String channel) { return null; }
    @POST @Path("/{iban}/deposit") public void deposit(@RestPath String iban, @RestForm long cents) { }
}
